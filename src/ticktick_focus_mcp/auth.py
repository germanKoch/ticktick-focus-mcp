"""OAuth authorization provider for TickTick Focus MCP server.

Acts as a self-contained OAuth 2.1 authorization server. During the
``/authorize`` step the user is redirected to a login page where they
enter TickTick credentials.  After a successful TickTick login an
authorization code is issued and the standard OAuth token exchange
proceeds.
"""

from __future__ import annotations

import os
import secrets
import time

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

# ---------------------------------------------------------------------------
# Global credentials – set after a successful OAuth login, read by tools
# ---------------------------------------------------------------------------

_ticktick_credentials: tuple[str, str, str] | None = None  # (user, pass, tz)
_ticktick_cookies: tuple[dict[str, str], str] | None = None  # (cookies, tz)


def set_credentials(username: str, password: str, timezone: str) -> None:
    global _ticktick_credentials, _ticktick_cookies
    _ticktick_credentials = (username, password, timezone)
    _ticktick_cookies = None  # clear cookies when credentials are set
    # Invalidate the cached TickTick client so it is recreated with the
    # new credentials on the next tool call.
    from . import server as _srv

    _srv._client = None


def get_credentials() -> tuple[str, str, str] | None:
    return _ticktick_credentials


def set_cookies(cookies: dict[str, str], timezone: str) -> None:
    global _ticktick_cookies, _ticktick_credentials
    _ticktick_cookies = (cookies, timezone)
    _ticktick_credentials = None  # clear credentials when cookies are set
    # Invalidate the cached TickTick client so it is recreated with the
    # new cookies on the next tool call.
    from . import server as _srv

    _srv._client = None


def get_cookies() -> tuple[dict[str, str], str] | None:
    return _ticktick_cookies


# ---------------------------------------------------------------------------
# OAuth provider
# ---------------------------------------------------------------------------


class _PendingAuth:
    __slots__ = ("client", "params")

    def __init__(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> None:
        self.client = client
        self.params = params


class TickTickOAuthProvider:
    """In-memory OAuth 2.1 authorization-server provider."""

    def __init__(self, server_url: str) -> None:
        self.server_url = server_url.rstrip("/")
        self._clients: dict[str, OAuthClientInformationFull] = {}
        self._pending: dict[str, _PendingAuth] = {}
        self._auth_codes: dict[str, AuthorizationCode] = {}
        self._access_tokens: dict[str, AccessToken] = {}
        self._refresh_tokens: dict[str, RefreshToken] = {}
        self._code_credentials: dict[str, tuple[str, str, str]] = {}

    # -- OAuthAuthorizationServerProvider protocol -------------------------

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self._clients.get(client_id)

    async def register_client(
        self, client_info: OAuthClientInformationFull
    ) -> None:
        self._clients[client_info.client_id] = client_info

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        session_id = secrets.token_urlsafe(32)
        self._pending[session_id] = _PendingAuth(client=client, params=params)
        return f"{self.server_url}/login?session={session_id}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        return self._auth_codes.get(authorization_code)

    async def exchange_authorization_code(
        self,
        client: OAuthClientInformationFull,
        authorization_code: AuthorizationCode,
    ) -> OAuthToken:
        creds = self._code_credentials.pop(authorization_code.code, None)
        if creds:
            set_credentials(*creds)

        self._auth_codes.pop(authorization_code.code, None)

        access_tok = secrets.token_urlsafe(32)
        refresh_tok = secrets.token_urlsafe(32)
        expires_in = 3600

        self._access_tokens[access_tok] = AccessToken(
            token=access_tok,
            client_id=client.client_id,
            scopes=authorization_code.scopes,
            expires_at=int(time.time()) + expires_in,
            resource=authorization_code.resource,
        )
        self._refresh_tokens[refresh_tok] = RefreshToken(
            token=refresh_tok,
            client_id=client.client_id,
            scopes=authorization_code.scopes,
        )

        return OAuthToken(
            access_token=access_tok,
            token_type="Bearer",
            expires_in=expires_in,
            refresh_token=refresh_tok,
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        return self._refresh_tokens.get(refresh_token)

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        self._refresh_tokens.pop(refresh_token.token, None)

        access_tok = secrets.token_urlsafe(32)
        new_refresh_tok = secrets.token_urlsafe(32)
        expires_in = 3600

        self._access_tokens[access_tok] = AccessToken(
            token=access_tok,
            client_id=client.client_id,
            scopes=scopes,
            expires_at=int(time.time()) + expires_in,
        )
        self._refresh_tokens[new_refresh_tok] = RefreshToken(
            token=new_refresh_tok,
            client_id=client.client_id,
            scopes=scopes,
        )

        return OAuthToken(
            access_token=access_tok,
            token_type="Bearer",
            expires_in=expires_in,
            refresh_token=new_refresh_tok,
        )

    async def load_access_token(self, token: str) -> AccessToken | None:
        at = self._access_tokens.get(token)
        if at and at.expires_at and at.expires_at < time.time():
            self._access_tokens.pop(token, None)
            return None
        return at

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        if isinstance(token, AccessToken):
            self._access_tokens.pop(token.token, None)
        else:
            self._refresh_tokens.pop(token.token, None)

    # -- Helpers for the /login custom route -------------------------------

    def get_pending(self, session_id: str) -> _PendingAuth | None:
        return self._pending.get(session_id)

    def complete_authorization(
        self,
        session_id: str,
        username: str | None = None,
        password: str | None = None,
        timezone: str | None = None,
    ) -> str:
        """Validate the session, create an auth code, return redirect URL.

        If username/password/timezone are provided, they are stored for
        credential-based login. If omitted (Google OAuth flow), cookies
        should already be stored globally via ``auth.set_cookies()``.
        """
        pending = self._pending.pop(session_id)

        code = secrets.token_urlsafe(32)
        self._auth_codes[code] = AuthorizationCode(
            code=code,
            scopes=pending.params.scopes or [],
            expires_at=time.time() + 300,
            client_id=pending.client.client_id,
            code_challenge=pending.params.code_challenge,
            redirect_uri=pending.params.redirect_uri,
            redirect_uri_provided_explicitly=pending.params.redirect_uri_provided_explicitly,
            resource=pending.params.resource,
        )
        if username and password and timezone:
            self._code_credentials[code] = (username, password, timezone)

        return construct_redirect_uri(
            str(pending.params.redirect_uri),
            code=code,
            state=pending.params.state,
        )


# ---------------------------------------------------------------------------
# Login page HTML
# ---------------------------------------------------------------------------

DEFAULT_GOOGLE_CLIENT_ID = "997272973300-qi8e5n2o6sp285aafqh320gupqh2cc93.apps.googleusercontent.com"
DEFAULT_GOOGLE_REDIRECT_URI = "https://ticktick-mcp.stellarfluxai.com/google-callback"

_LOGIN_PAGE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>TickTick Focus MCP &mdash; Sign In</title>
<style>
body{font-family:system-ui,sans-serif;max-width:400px;margin:80px auto;padding:0 20px;color:#1a1a1a}
h1{font-size:1.4em;margin-bottom:4px}
p.sub{color:#555;margin-top:4px}
label{display:block;margin-top:16px;font-weight:500;font-size:.9em}
input{width:100%;padding:10px;margin-top:4px;border:1px solid #ccc;border-radius:6px;box-sizing:border-box;font-size:1em}
input:focus{outline:none;border-color:#4285f4;box-shadow:0 0 0 2px rgba(66,133,244,.2)}
button,.google-btn{margin-top:24px;padding:12px;width:100%;border:none;border-radius:6px;font-size:1em;cursor:pointer;box-sizing:border-box;text-align:center;text-decoration:none;display:block}
button{background:#4285f4;color:#fff}
button:hover{background:#3367d6}
.google-btn{background:#fff;color:#444;border:1px solid #ccc;display:flex;align-items:center;justify-content:center;gap:10px}
.google-btn:hover{background:#f7f7f7;border-color:#aaa}
.google-btn svg{width:18px;height:18px;flex-shrink:0}
.divider{display:flex;align-items:center;margin:28px 0 4px;color:#999;font-size:.85em}
.divider::before,.divider::after{content:'';flex:1;border-bottom:1px solid #ddd}
.divider::before{margin-right:12px}
.divider::after{margin-left:12px}
.error{color:#d93025;margin-top:16px;font-size:.9em}
</style>
</head>
<body>
<h1>TickTick Focus MCP</h1>
<p class="sub">Sign in with your TickTick account.</p>
$error
<a class="google-btn" href="$google_oauth_url">
<svg viewBox="0 0 48 48"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg>
Sign in with Google
</a>
<div class="divider">or</div>
<form method="POST">
<input type="hidden" name="session" value="$session">
<label>Email<input type="email" name="username" required></label>
<label>Password<input type="password" name="password" required></label>
<button type="submit">Sign in with email</button>
</form>
</body>
</html>"""

_GOOGLE_CALLBACK_PAGE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>TickTick Focus MCP &mdash; Google Sign In</title>
<style>
body{font-family:system-ui,sans-serif;max-width:400px;margin:80px auto;padding:0 20px;color:#1a1a1a;text-align:center}
h1{font-size:1.4em;margin-bottom:4px}
p{color:#555;margin-top:12px}
.error{color:#d93025;margin-top:16px;font-size:.9em}
.spinner{display:inline-block;width:24px;height:24px;border:3px solid #ddd;border-top-color:#4285f4;border-radius:50%;animation:spin .8s linear infinite;margin:24px auto}
@keyframes spin{to{transform:rotate(360deg)}}
</style>
</head>
<body>
<h1>TickTick Focus MCP</h1>
<div id="status">
<div class="spinner"></div>
<p>Completing sign in...</p>
</div>
<script>
(function() {
  var hash = window.location.hash.substring(1);
  var params = new URLSearchParams(hash);
  var accessToken = params.get('access_token');
  var state = params.get('state');

  if (!accessToken || !state) {
    document.getElementById('status').innerHTML =
      '<p class="error">Missing access token or session. Please try again.</p>';
    return;
  }

  fetch('$base_url/google-login', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({token: accessToken, session: state})
  })
  .then(function(resp) { return resp.json(); })
  .then(function(data) {
    if (data.error) {
      document.getElementById('status').innerHTML =
        '<p class="error">' + data.error + '</p>';
    } else if (data.redirect_url) {
      window.location.href = data.redirect_url;
    } else {
      document.getElementById('status').innerHTML =
        '<p class="error">Unexpected response from server.</p>';
    }
  })
  .catch(function(err) {
    document.getElementById('status').innerHTML =
      '<p class="error">Error: ' + err.message + '</p>';
  });
})();
</script>
</body>
</html>"""


def render_login_page(session_id: str, error: str = "", server_url: str = "") -> str:
    google_client_id = os.environ.get("GOOGLE_CLIENT_ID", DEFAULT_GOOGLE_CLIENT_ID)
    google_redirect_uri = os.environ.get("GOOGLE_REDIRECT_URI", DEFAULT_GOOGLE_REDIRECT_URI)
    scope = "https://www.googleapis.com/auth/userinfo.profile https://www.googleapis.com/auth/userinfo.email"

    google_oauth_url = (
        f"https://accounts.google.com/o/oauth2/v2/auth"
        f"?client_id={google_client_id}"
        f"&redirect_uri={google_redirect_uri}"
        f"&response_type=token"
        f"&scope={scope}"
        f"&state={session_id}"
    )

    error_html = f'<p class="error">{error}</p>' if error else ""
    return (
        _LOGIN_PAGE
        .replace("$error", error_html)
        .replace("$session", session_id)
        .replace("$google_oauth_url", google_oauth_url)
    )


def render_google_callback_page(server_url: str = "") -> str:
    return _GOOGLE_CALLBACK_PAGE.replace("$base_url", server_url)
