"""OAuth authorization provider for TickTick Focus MCP server.

Acts as a self-contained OAuth 2.1 authorization server. During the
``/authorize`` step the user is redirected to a login page where they
enter TickTick credentials.  After a successful TickTick login an
authorization code is issued and the standard OAuth token exchange
proceeds.
"""

from __future__ import annotations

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


def set_credentials(username: str, password: str, timezone: str) -> None:
    global _ticktick_credentials
    _ticktick_credentials = (username, password, timezone)
    # Invalidate the cached TickTick client so it is recreated with the
    # new credentials on the next tool call.
    from . import server as _srv

    _srv._client = None


def get_credentials() -> tuple[str, str, str] | None:
    return _ticktick_credentials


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
        username: str,
        password: str,
        timezone: str,
    ) -> str:
        """Validate the session, create an auth code, return redirect URL."""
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
        self._code_credentials[code] = (username, password, timezone)

        return construct_redirect_uri(
            str(pending.params.redirect_uri),
            code=code,
            state=pending.params.state,
        )


# ---------------------------------------------------------------------------
# Login page HTML
# ---------------------------------------------------------------------------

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
button{margin-top:24px;padding:12px;width:100%;background:#4285f4;color:#fff;border:none;border-radius:6px;font-size:1em;cursor:pointer}
button:hover{background:#3367d6}
.error{color:#d93025;margin-top:16px;font-size:.9em}
</style>
</head>
<body>
<h1>TickTick Focus MCP</h1>
<p class="sub">Sign in with your TickTick account.</p>
$error
<form method="POST">
<input type="hidden" name="session" value="$session">
<label>Email<input type="email" name="username" required autofocus></label>
<label>Password<input type="password" name="password" required></label>
<button type="submit">Sign in</button>
</form>
</body>
</html>"""


def render_login_page(session_id: str, error: str = "") -> str:
    error_html = f'<p class="error">{error}</p>' if error else ""
    return _LOGIN_PAGE.replace("$error", error_html).replace("$session", session_id)
