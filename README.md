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

## Transport modes

The server supports two transport modes: **stdio** (default) and **HTTP with OAuth**.

### Option A: stdio (environment variables)

Credentials are passed via environment variables. No browser login required.

| Variable | Required | Description |
|---|---|---|
| `TICKTICK_USERNAME` | Yes | TickTick account email |
| `TICKTICK_PASSWORD` | Yes | TickTick account password |
| `TICKTICK_TIMEZONE` | No | IANA timezone (default: `Europe/Moscow`) |

Claude Desktop config:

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

### Option B: HTTP with OAuth

The server runs as an HTTP server with OAuth 2.1 authentication. When a client connects, the user is redirected to a browser login form to enter TickTick credentials. No environment variables needed for credentials.

Start the server:

```bash
ticktick-focus-mcp --transport http --port 8000
```

Claude Desktop / Claude Code config:

```json
{
  "mcpServers": {
    "ticktick-focus": {
      "url": "http://localhost:8000/mcp"
    }
  }
}
```

CLI options for HTTP mode:

| Flag | Default | Description |
|---|---|---|
| `--transport http` | `stdio` | Enable HTTP transport with OAuth |
| `--host` | `localhost` | Bind address |
| `--port` | `8000` | Port number |

The `TICKTICK_TIMEZONE` env var is still used in HTTP mode (default: `Europe/Moscow`).

## Authentication

The server authenticates with TickTick's web API using username/password. Sessions are managed automatically with cookie and CSRF token handling, including re-authentication on 401 responses.

In HTTP mode, the server acts as its own OAuth 2.1 authorization server. The OAuth flow redirects the user to a login page served by the MCP server itself. After successful TickTick login, an OAuth access token is issued to the MCP client. Tokens are stored in memory and lost on server restart.
