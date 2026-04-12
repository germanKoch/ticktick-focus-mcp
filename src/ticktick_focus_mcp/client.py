"""TickTick Focus API client using unofficial (web app) endpoints."""

from __future__ import annotations

import logging
import time

import httpx

from .models import (
    CurrentFocus,
    FocusPreferences,
    FocusRecord,
    FocusStatistics,
    FocusTask,
)

logger = logging.getLogger(__name__)

API_BASE = "https://api.ticktick.com"
FOCUS_BASE = "https://ms.ticktick.com"

X_DEVICE = (
    '{"platform":"web","os":"macOS 10.15.7","device":"Python httpx",'
    '"name":"ticktick-focus-mcp","version":8031,"channel":"website","campaign":""}'
)


class TickTickAuthError(Exception):
    pass


class TickTickAPIError(Exception):
    pass


class TickTickFocusClient:
    """Client for TickTick's unofficial Focus API."""

    def __init__(self, username: str, password: str, timezone: str = "Europe/Moscow") -> None:
        self._username = username
        self._password = password
        self._timezone = timezone
        self._cookies: dict[str, str] = {}
        self._csrf_token: str = ""
        self._last_point: int = 0
        self._http = httpx.AsyncClient(timeout=30.0)
        self._authenticated: bool = False

    @classmethod
    def from_cookies(cls, cookies: dict[str, str], timezone: str = "Europe/Moscow") -> "TickTickFocusClient":
        """Create a client with pre-set cookies (no username/password needed)."""
        instance = cls.__new__(cls)
        instance._username = ""
        instance._password = ""
        instance._timezone = timezone
        instance._cookies = dict(cookies)
        instance._csrf_token = cookies.get("_csrf_token", "")
        instance._last_point = 0
        instance._http = httpx.AsyncClient(timeout=30.0, cookies=cookies)
        instance._authenticated = True
        return instance

    async def close(self) -> None:
        await self._http.aclose()

    # ── Auth ─────────────────────────────────────────────────────────

    def _common_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "X-Device": X_DEVICE,
            "x-tz": self._timezone,
        }
        if self._csrf_token:
            headers["X-Csrftoken"] = self._csrf_token
        return headers

    async def login(self) -> None:
        """Authenticate via username/password and store session cookies."""
        logger.info("Logging in to TickTick as %s", self._username)
        resp = await self._http.post(
            f"{API_BASE}/api/v2/user/signon",
            params={"wc": "true", "remember": "true"},
            headers={
                "Content-Type": "application/json",
                "X-Device": X_DEVICE,
            },
            json={"username": self._username, "password": self._password},
        )

        if resp.status_code != 200:
            body = resp.text
            raise TickTickAuthError(f"Login failed ({resp.status_code}): {body}")

        self._extract_cookies(resp)
        self._authenticated = True
        logger.info("Login successful")

    async def login_with_google_token(self, google_access_token: str) -> None:
        """Authenticate via Google access token and store session cookies."""
        logger.info("Logging in to TickTick via Google OAuth")
        resp = await self._http.get(
            f"{API_BASE}/api/v2/user/sign/google/validate",
            params={"access_token": google_access_token, "platform": "web"},
            headers={
                "X-Device": X_DEVICE,
            },
        )

        if resp.status_code != 200:
            body = resp.text
            raise TickTickAuthError(f"Google login failed ({resp.status_code}): {body}")

        self._extract_cookies(resp)
        self._authenticated = True
        logger.info("Google login successful")

    def _extract_cookies(self, resp: httpx.Response) -> None:
        """Extract cookies from a login response."""
        # Extract cookies from response
        for cookie in resp.cookies.jar:
            self._cookies[cookie.name] = cookie.value

        # Also store cookies that the httpx client collected
        for cookie in self._http.cookies.jar:
            self._cookies[cookie.name] = cookie.value

        # Extract CSRF token
        self._csrf_token = self._cookies.get("_csrf_token", "")

        if not self._cookies.get("t"):
            # 't' cookie may not be accessible if HttpOnly — but httpx handles it
            # The httpx client stores cookies automatically for subsequent requests
            logger.debug("Cookie 't' not found in parsed cookies, relying on httpx cookie jar")

    def get_cookies(self) -> dict[str, str]:
        """Return a copy of the current session cookies."""
        return dict(self._cookies)

    async def _ensure_auth(self) -> None:
        """Login if not yet authenticated."""
        if self._authenticated:
            return
        if not self._http.cookies:
            await self.login()

    async def _request(
        self, method: str, url: str, json: dict | list | None = None
    ) -> httpx.Response:
        """Make an authenticated request with auto-login on 401."""
        await self._ensure_auth()
        resp = await self._http.request(
            method, url, headers=self._common_headers(), json=json
        )
        if resp.status_code == 401:
            logger.info("Got 401, re-authenticating")
            await self.login()
            resp = await self._http.request(
                method, url, headers=self._common_headers(), json=json
            )
        if resp.status_code >= 400:
            raise TickTickAPIError(
                f"{method} {url} failed ({resp.status_code}): {resp.text}"
            )
        return resp

    async def _get(self, path: str, params: dict | None = None) -> dict | list:
        url = f"{API_BASE}{path}"
        if params:
            url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
        resp = await self._request("GET", url)
        return resp.json()

    async def _post(self, url: str, json: dict | list | None = None) -> dict | list:
        resp = await self._request("POST", url, json=json)
        return resp.json()

    # ── Focus Timeline (read history) ────────────────────────────────

    async def get_timeline(
        self, before_timestamp_ms: int | None = None, limit: int = 31
    ) -> list[FocusRecord]:
        """Get focus session history, newest first.

        Args:
            before_timestamp_ms: Get sessions before this Unix timestamp (ms).
                                 None = most recent.
            limit: Max items (API returns ~31 per page).
        """
        params: dict[str, str] = {}
        if before_timestamp_ms is not None:
            params["to"] = str(before_timestamp_ms)

        data = await self._get("/api/v2/pomodoros/timeline", params or None)
        if not isinstance(data, list):
            return []

        records: list[FocusRecord] = []
        for item in data[:limit]:
            tasks = [
                FocusTask(
                    task_id=t.get("taskId"),
                    title=t.get("title"),
                    project_name=t.get("projectName"),
                    timer_id=t.get("timerId"),
                    timer_name=t.get("timerName"),
                    start_time=t.get("startTime"),
                    end_time=t.get("endTime"),
                )
                for t in item.get("tasks", [])
            ]
            records.append(
                FocusRecord(
                    id=item["id"],
                    type=item.get("type", 0),
                    start_time=item.get("startTime", ""),
                    end_time=item.get("endTime", ""),
                    status=item.get("status", 0),
                    pause_duration=item.get("pauseDuration", 0),
                    adjust_time=item.get("adjustTime", 0),
                    note=item.get("note", ""),
                    etag=item.get("etag", ""),
                    tasks=tasks,
                    added=item.get("added", False),
                )
            )
        return records

    # ── Statistics ───────────────────────────────────────────────────

    async def get_statistics(self) -> FocusStatistics:
        data = await self._get("/api/v2/pomodoros/statistics/generalForDesktop")
        return FocusStatistics(
            today_pomo_count=data.get("todayPomoCount", 0),
            total_pomo_count=data.get("totalPomoCount", 0),
            today_pomo_duration=data.get("todayPomoDuration", 0),
            total_pomo_duration=data.get("totalPomoDuration", 0),
        )

    # ── Preferences ──────────────────────────────────────────────────

    async def get_preferences(self) -> FocusPreferences:
        data = await self._get("/api/v2/user/preferences/pomodoro")
        return FocusPreferences(
            pomo_duration=data.get("pomoDuration", 25),
            short_break_duration=data.get("shortBreakDuration", 5),
            long_break_duration=data.get("longBreakDuration", 15),
            long_break_interval=data.get("longBreakInterval", 4),
            pomo_goal=data.get("pomoGoal", 0),
            auto_pomo=data.get("autoPomo", False),
            auto_break=data.get("autoBreak", False),
        )

    # ── Current Focus State ──────────────────────────────────────────

    async def get_current_focus(self) -> CurrentFocus | None:
        """Get currently active focus session via focusOp sync."""
        data = await self._post(
            f"{FOCUS_BASE}/focus/batch/focusOp",
            json={"lastPoint": self._last_point, "opList": []},
        )
        if isinstance(data, dict) and "point" in data:
            self._last_point = data["point"]

        current = data.get("current") if isinstance(data, dict) else None
        if not current or current.get("exited", True):
            return None

        return CurrentFocus(
            id=current.get("id", ""),
            type=current.get("type", 0),
            status=current.get("status", 0),
            duration=current.get("duration", 0),
            start_time=current.get("startTime", ""),
            end_time=current.get("endTime", ""),
            exited=current.get("exited", False),
            pomo_count=current.get("pomoCount", 0),
            auto_pomo_left=current.get("autoPomoLeft", 0),
            pause_logs=current.get("pauseLogs", []),
            focus_tasks=current.get("focusTasks", []),
        )

    # ── CRUD on Focus Records ────────────────────────────────────────

    async def update_focus_record(
        self,
        record_id: str,
        etag: str,
        *,
        note: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
    ) -> str:
        """Update a focus record. Returns the new etag."""
        # First fetch the record to get current state
        timeline = await self.get_timeline()
        existing = next((r for r in timeline if r.id == record_id), None)
        if not existing:
            raise TickTickAPIError(f"Record {record_id} not found in recent timeline")

        update_payload: dict = {
            "id": record_id,
            "etag": etag,
            "startTime": start_time or existing.start_time,
            "endTime": end_time or existing.end_time,
            "status": existing.status,
            "pauseDuration": existing.pause_duration,
            "tasks": [
                {k: v for k, v in t.model_dump().items() if v is not None}
                for t in existing.tasks
            ],
        }
        if note is not None:
            update_payload["note"] = note

        # Convert task field names back to camelCase
        for task in update_payload["tasks"]:
            for snake, camel in [
                ("task_id", "taskId"),
                ("start_time", "startTime"),
                ("end_time", "endTime"),
                ("project_name", "projectName"),
                ("timer_id", "timerId"),
                ("timer_name", "timerName"),
            ]:
                if snake in task:
                    task[camel] = task.pop(snake)

        data = await self._post(
            f"{API_BASE}/api/v2/batch/pomodoro",
            json={"add": [], "delete": [], "update": [update_payload]},
        )
        new_etag = ""
        if isinstance(data, dict):
            id2etag = data.get("id2etag", {})
            new_etag = id2etag.get(record_id, etag)
            errors = data.get("id2error", {})
            if errors.get(record_id):
                raise TickTickAPIError(f"Update error: {errors[record_id]}")
        return new_etag

    async def delete_focus_record(self, record_id: str) -> None:
        """Delete a focus record."""
        data = await self._post(
            f"{API_BASE}/api/v2/batch/pomodoro",
            json={"add": [], "delete": [record_id], "update": []},
        )
        if isinstance(data, dict):
            errors = data.get("id2error", {})
            if errors.get(record_id):
                raise TickTickAPIError(f"Delete error: {errors[record_id]}")
