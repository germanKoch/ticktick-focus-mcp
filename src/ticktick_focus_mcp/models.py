from __future__ import annotations

from pydantic import BaseModel


class FocusTask(BaseModel, extra="allow"):
    """A task linked to a focus session."""

    task_id: str | None = None
    title: str | None = None
    project_name: str | None = None
    timer_id: str | None = None
    timer_name: str | None = None
    start_time: str | None = None
    end_time: str | None = None


class FocusRecord(BaseModel, extra="allow"):
    """A completed focus session from the timeline."""

    id: str
    type: int  # 0=pomodoro, 1=stopwatch
    start_time: str
    end_time: str
    status: int  # 1=completed, 3=dropped
    pause_duration: int = 0  # seconds
    adjust_time: int = 0  # seconds
    note: str = ""
    etag: str = ""
    tasks: list[FocusTask] = []
    added: bool = False

    @property
    def type_name(self) -> str:
        return "pomodoro" if self.type == 0 else "stopwatch"

    @property
    def status_name(self) -> str:
        return {0: "running", 1: "completed", 2: "break", 3: "dropped"}.get(
            self.status, f"unknown({self.status})"
        )


class FocusStatistics(BaseModel):
    """Overview statistics."""

    today_pomo_count: int = 0
    total_pomo_count: int = 0
    today_pomo_duration: int = 0  # minutes
    total_pomo_duration: int = 0  # minutes


class FocusPreferences(BaseModel, extra="allow"):
    """Pomodoro settings."""

    pomo_duration: int = 25
    short_break_duration: int = 5
    long_break_duration: int = 15
    long_break_interval: int = 4
    pomo_goal: int = 0
    auto_pomo: bool = False
    auto_break: bool = False


class CurrentFocus(BaseModel, extra="allow"):
    """Currently active focus session."""

    id: str
    type: int  # 0=pomodoro, 1=stopwatch
    status: int  # 0=running, 1=paused, 3=dropped
    duration: int = 0  # minutes (0 for stopwatch)
    start_time: str = ""
    end_time: str = ""
    exited: bool = False
    pomo_count: int = 0
    auto_pomo_left: int = 0
    pause_logs: list[dict] = []
    focus_tasks: list[dict] = []

    @property
    def type_name(self) -> str:
        return "pomodoro" if self.type == 0 else "stopwatch"

    @property
    def status_name(self) -> str:
        return {0: "running", 1: "paused", 2: "break", 3: "ended"}.get(
            self.status, f"unknown({self.status})"
        )
