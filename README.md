# ticktick-focus-mcp

MCP server for TickTick's Focus feature (Pomodoro & Stopwatch). Provides tools to view statistics, browse session history, check active sessions, and manage focus records through the unofficial TickTick API.

## Tools

| Tool | Description |
|---|---|
| `get_focus_statistics` | Today's and all-time pomodoro count and duration |
| `get_focus_preferences` | Pomodoro timer settings (durations, breaks, daily goal) |
| `get_focus_timeline` | Paginated session history with filtering by type |
| `get_current_focus` | Currently active focus session |
| `update_focus_record` | Update note or timestamps of a focus record (requires etag) |
| `delete_focus_record` | Permanently delete a focus record |

## Setup

### Requirements

- Python 3.11+

### Installation

```bash
pip install -e .
```

### Environment variables

| Variable | Required | Description |
|---|---|---|
| `TICKTICK_USERNAME` | Yes | TickTick account email |
| `TICKTICK_PASSWORD` | Yes | TickTick account password |
| `TICKTICK_TIMEZONE` | No | IANA timezone (default: `Europe/Moscow`) |

### Claude Desktop config

```json
{
  "mcpServers": {
    "ticktick-focus": {
      "command": "ticktick-focus-mcp",
      "env": {
        "TICKTICK_USERNAME": "your-email@example.com",
        "TICKTICK_PASSWORD": "your-password",
        "TICKTICK_TIMEZONE": "America/New_York"
      }
    }
  }
}
```

Or with `uv`:

```json
{
  "mcpServers": {
    "ticktick-focus": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/ticktick-focus-mcp", "ticktick-focus-mcp"],
      "env": {
        "TICKTICK_USERNAME": "your-email@example.com",
        "TICKTICK_PASSWORD": "your-password"
      }
    }
  }
}
```

## Authentication

The server authenticates with TickTick's web API using username/password. Sessions are managed automatically with cookie and CSRF token handling, including re-authentication on 401 responses.
