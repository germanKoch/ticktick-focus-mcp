"""TickTick Focus MCP server — Pomodoro & Stopwatch session tracking."""

from __future__ import annotations

import argparse
import logging
import os
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .client import TickTickAuthError, TickTickFocusClient

logger = logging.getLogger(__name__)

INSTRUCTIONS = (
    "TickTick Focus session tracker. Provides read access to Pomodoro and "
    "Stopwatch focus sessions, statistics, preferences, and current active "
    "session. Can also update and delete focus records."
)

# Module-level instance used in stdio mode.  Tools are registered on it via
# decorators and later *also* registered on the HTTP instance when needed.
mcp = FastMCP("ticktick-focus", instructions=INSTRUCTIONS)

_client: TickTickFocusClient | None = None


def _get_client() -> TickTickFocusClient:
    global _client
    if _client is None:
        from . import auth

        # Prefer cookies (from Google OAuth flow)
        cookie_data = auth.get_cookies()
        if cookie_data:
            cookies, timezone = cookie_data
            _client = TickTickFocusClient.from_cookies(cookies, timezone)
        else:
            # Fall back to credentials (from email/password flow or env vars)
            creds = auth.get_credentials()
            if creds:
                username, password, timezone = creds
            else:
                username = os.environ.get("TICKTICK_USERNAME", "")
                password = os.environ.get("TICKTICK_PASSWORD", "")
                timezone = os.environ.get("TICKTICK_TIMEZONE", "Europe/Moscow")
            if not username or not password:
                raise TickTickAuthError(
                    "Not authenticated. Use OAuth login or set "
                    "TICKTICK_USERNAME / TICKTICK_PASSWORD env vars."
                )
            _client = TickTickFocusClient(username, password, timezone)
    return _client


# ── Tools ────────────────────────────────────────────────────────────


@mcp.tool()
async def get_focus_statistics() -> str:
    """Get focus overview: today's and total pomodoro count and duration."""
    client = _get_client()
    stats = await client.get_statistics()
    total_h = stats.total_pomo_duration // 60
    total_m = stats.total_pomo_duration % 60
    today_h = stats.today_pomo_duration // 60
    today_m = stats.today_pomo_duration % 60
    return (
        f"Today: {stats.today_pomo_count} pomos, {today_h}h {today_m}m\n"
        f"Total: {stats.total_pomo_count} pomos, {total_h}h {total_m}m"
    )


@mcp.tool()
async def get_focus_preferences() -> str:
    """Get pomodoro timer settings (duration, breaks, auto-start)."""
    client = _get_client()
    prefs = await client.get_preferences()
    return (
        f"Pomo duration: {prefs.pomo_duration} min\n"
        f"Short break: {prefs.short_break_duration} min\n"
        f"Long break: {prefs.long_break_duration} min (every {prefs.long_break_interval} pomos)\n"
        f"Daily goal: {prefs.pomo_goal or 'not set'}\n"
        f"Auto-pomo: {prefs.auto_pomo}, Auto-break: {prefs.auto_break}"
    )


@mcp.tool()
async def get_focus_timeline(
    limit: Annotated[
        int, Field(description="Max number of sessions to return", ge=1, le=100)
    ] = 20,
    before_timestamp_ms: Annotated[
        int | None,
        Field(
            description=(
                "Get sessions before this Unix timestamp in milliseconds. "
                "Use the last session's start_time to paginate. None = most recent."
            )
        ),
    ] = None,
    session_type: Annotated[
        str | None,
        Field(description="Filter by type: 'pomodoro', 'stopwatch', or null for all"),
    ] = None,
) -> str:
    """Get focus session history (pomodoro & stopwatch), newest first.

    Returns sessions with id, type, start/end times, duration, note, and linked tasks.
    Use before_timestamp_ms for pagination to get older sessions.
    """
    client = _get_client()
    records = await client.get_timeline(before_timestamp_ms, limit=100)

    # Filter by type
    if session_type == "pomodoro":
        records = [r for r in records if r.type == 0]
    elif session_type == "stopwatch":
        records = [r for r in records if r.type == 1]

    records = records[:limit]

    if not records:
        return "No focus sessions found."

    lines: list[str] = []
    for r in records:
        duration_parts = []
        # Compute duration from start/end
        if r.start_time and r.end_time:
            from datetime import datetime

            try:
                fmt = "%Y-%m-%dT%H:%M:%S.%f%z"
                start = datetime.strptime(r.start_time, fmt)
                end = datetime.strptime(r.end_time, fmt)
                diff = int((end - start).total_seconds())
                h, rem = divmod(diff, 3600)
                m, s = divmod(rem, 60)
                if h:
                    duration_parts.append(f"{h}h")
                if m:
                    duration_parts.append(f"{m}m")
                if not duration_parts:
                    duration_parts.append(f"{s}s")
            except ValueError:
                pass

        duration_str = " ".join(duration_parts) if duration_parts else "?"
        task_info = ""
        if r.tasks and r.tasks[0].title:
            task_info = f" | task: {r.tasks[0].title}"
            if r.tasks[0].project_name:
                task_info += f" ({r.tasks[0].project_name})"

        note_info = f" | note: {r.note}" if r.note else ""

        lines.append(
            f"[{r.id}] {r.type_name} {r.status_name} | "
            f"{r.start_time} → {r.end_time} ({duration_str})"
            f"{note_info}{task_info} | etag={r.etag}"
        )

    return "\n".join(lines)


@mcp.tool()
async def get_current_focus() -> str:
    """Get the currently active focus session (if any)."""
    client = _get_client()
    current = await client.get_current_focus()
    if current is None:
        return "No active focus session."

    info = (
        f"Type: {current.type_name}\n"
        f"Status: {current.status_name}\n"
        f"Start: {current.start_time}\n"
        f"End: {current.end_time}\n"
    )
    if current.type == 0:
        info += f"Duration: {current.duration} min\n"
        info += f"Pomo count: {current.pomo_count}\n"
    if current.pause_logs:
        info += f"Pauses: {len(current.pause_logs)}\n"
    return info


@mcp.tool()
async def update_focus_record(
    record_id: Annotated[str, Field(description="Focus record ID (from get_focus_timeline)")],
    etag: Annotated[str, Field(description="Current etag of the record (from get_focus_timeline)")],
    note: Annotated[
        str | None, Field(description="New note text (null to keep current)")
    ] = None,
    start_time: Annotated[
        str | None,
        Field(description="New start time in ISO format with timezone, e.g. 2026-03-10T19:30:52.000+0000"),
    ] = None,
    end_time: Annotated[
        str | None,
        Field(description="New end time in ISO format with timezone, e.g. 2026-03-10T20:01:25.000+0000"),
    ] = None,
) -> str:
    """Update a focus record's note or times. Returns the new etag."""
    client = _get_client()
    new_etag = await client.update_focus_record(
        record_id, etag, note=note, start_time=start_time, end_time=end_time
    )
    return f"Updated. New etag: {new_etag}"


@mcp.tool()
async def delete_focus_record(
    record_id: Annotated[str, Field(description="Focus record ID to delete")],
) -> str:
    """Delete a focus record permanently."""
    client = _get_client()
    await client.delete_focus_record(record_id)
    return f"Deleted record {record_id}"


# ── HTTP server with OAuth ───────────────────────────────────────────


def _create_http_server(host: str, port: int, base_url: str | None = None) -> FastMCP:
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
    from mcp.server.transport_security import TransportSecuritySettings

    from . import auth
    from .auth import TickTickOAuthProvider, render_google_callback_page, render_login_page

    if base_url:
        server_url = base_url.rstrip("/")
    else:
        url_host = "localhost" if host == "0.0.0.0" else host
        server_url = f"http://{url_host}:{port}"
    provider = TickTickOAuthProvider(server_url)

    # Extract hostname for DNS rebinding protection whitelist
    from urllib.parse import urlparse

    parsed = urlparse(server_url)
    allowed_host = parsed.hostname or "localhost"

    server = FastMCP(
        "ticktick-focus",
        instructions=INSTRUCTIONS,
        auth_server_provider=provider,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[
                allowed_host,
                f"{allowed_host}:{port}",
                f"127.0.0.1:{port}",
                "localhost",
                f"localhost:{port}",
            ],
        ),
        auth=AuthSettings(
            issuer_url=server_url,
            resource_server_url=f"{server_url}/mcp",
            client_registration_options=ClientRegistrationOptions(enabled=True),
        ),
        host=host,
        port=port,
    )

    @server.custom_route("/login", methods=["GET", "POST"])
    async def login(request: Request) -> Response:
        if request.method == "GET":
            session_id = request.query_params.get("session", "")
            if not provider.get_pending(session_id):
                return HTMLResponse(
                    render_login_page("", error="Invalid or expired session.", server_url=server_url),
                    status_code=400,
                )
            return HTMLResponse(render_login_page(session_id, server_url=server_url))

        # POST — validate TickTick credentials
        form = await request.form()
        session_id = str(form.get("session", ""))
        username = str(form.get("username", ""))
        password = str(form.get("password", ""))

        if not provider.get_pending(session_id):
            return HTMLResponse(
                render_login_page("", error="Session expired, please try again.", server_url=server_url),
                status_code=400,
            )

        timezone = os.environ.get("TICKTICK_TIMEZONE", "Europe/Moscow")
        test_client = TickTickFocusClient(username, password, timezone)
        try:
            await test_client.login()
        except TickTickAuthError as exc:
            error_msg = str(exc)
            if "500" in error_msg:
                error_msg = (
                    "TickTick rejected the login (500). "
                    "If you signed up with Google, set a password in "
                    "TickTick Settings → Account first."
                )
            else:
                error_msg = "Invalid email or password."
            return HTMLResponse(
                render_login_page(session_id, error=error_msg, server_url=server_url)
            )
        finally:
            await test_client.close()

        redirect_url = provider.complete_authorization(
            session_id, username, password, timezone
        )
        return RedirectResponse(url=redirect_url, status_code=302)

    @server.custom_route("/google-callback", methods=["GET"])
    async def google_callback(request: Request) -> Response:
        """Serve the page that extracts the Google OAuth hash fragment."""
        return HTMLResponse(render_google_callback_page(server_url))

    @server.custom_route("/google-login", methods=["POST"])
    async def google_login(request: Request) -> Response:
        """Exchange Google access token for TickTick session cookies."""
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

        google_token = body.get("token", "")
        session_id = body.get("session", "")

        if not google_token or not session_id:
            return JSONResponse(
                {"error": "Missing token or session."}, status_code=400
            )

        if not provider.get_pending(session_id):
            return JSONResponse(
                {"error": "Invalid or expired session. Please try again."},
                status_code=400,
            )

        timezone = os.environ.get("TICKTICK_TIMEZONE", "Europe/Moscow")
        test_client = TickTickFocusClient("", "", timezone)
        try:
            await test_client.login_with_google_token(google_token)
        except TickTickAuthError as exc:
            return JSONResponse(
                {"error": f"TickTick Google login failed: {exc}"},
                status_code=401,
            )

        # Store cookies globally for the MCP tools to use
        cookies = test_client.get_cookies()
        await test_client.close()

        auth.set_cookies(cookies, timezone)

        # Complete the OAuth authorization flow (no credentials to store)
        redirect_url = provider.complete_authorization(session_id)

        return JSONResponse({"redirect_url": redirect_url})

    # Register the same tools on the HTTP server instance
    for tool_fn in [
        get_focus_statistics,
        get_focus_preferences,
        get_focus_timeline,
        get_current_focus,
        update_focus_record,
        delete_focus_record,
    ]:
        server.tool()(tool_fn)

    return server


# ── Entry point ──────────────────────────────────────────────────────


def main() -> None:
    logging.basicConfig(level=logging.INFO)

    parser = argparse.ArgumentParser(description="TickTick Focus MCP server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="Transport mode (default: stdio)",
    )
    parser.add_argument(
        "--host", default="localhost", help="HTTP host (default: localhost)"
    )
    parser.add_argument(
        "--port", type=int, default=8000, help="HTTP port (default: 8000)"
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="External base URL when behind a reverse proxy (e.g. https://ticktick-mcp.example.com)",
    )
    args = parser.parse_args()

    if args.transport == "http":
        server = _create_http_server(args.host, args.port, args.base_url)

        # Claude sends POST /authorize with params in query string, but
        # the MCP SDK only reads form body for POST.  Work around this by
        # converting POST→GET for /authorize so query_params are used.
        import anyio
        import uvicorn

        async def _run_http() -> None:
            app = server.streamable_http_app()

            async def _fixed_app(scope, receive, send):  # type: ignore[no-untyped-def]
                if (
                    scope["type"] == "http"
                    and scope["path"] == "/authorize"
                    and scope["method"] == "POST"
                    and scope.get("query_string")
                ):
                    scope = dict(scope, method="GET")
                await app(scope, receive, send)

            config = uvicorn.Config(
                _fixed_app, host=args.host, port=args.port, log_level="info"
            )
            srv = uvicorn.Server(config)
            await srv.serve()

        anyio.run(_run_http)
    else:
        mcp.run(transport="stdio")
