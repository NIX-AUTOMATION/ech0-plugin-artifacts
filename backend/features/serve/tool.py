"""serve: the `serve` tool, which starts, stops and restarts a web app on this computer (`start`, `stop`, `restart`).

The tool only declares itself; the panel runs it (features/serve/handler.py, reached through serve_tools.llamar and
`POST /apps/agent`), so an app survives the MCP server being turned off and on."""

from mcp import types

from ...domain.rules import EDGE_PORT  # the edge's port: ECH0_BRIDGE_PORT, else 8767 (SEAMS.md 2.5)

DESCRIPCION = (
    "Starts, stops or restarts a web app or server on this computer (Vite, Next, Streamlit, Flask, a "
    "static folder…) and shows it in the ECH0 canvas. It runs the given command and stops processes. "
    "action: start (name + command, optional cwd, port, strip_prefix), stop (name), restart (name). "
    "Without cwd, a new app runs in a new ECH0 artifact folder named after it (its own git history). "
    "name: lowercase letters, digits and dashes; the app lives at /app/<name>/ and at "
    f"http://<name>.localhost:{EDGE_PORT}/. ECH0 sets PORT and BASE_PATH=/app/<name>/ in the app's environment: "
    "the app listens on 127.0.0.1:$PORT with $BASE_PATH as its base path (vite --base $BASE_PATH, "
    "streamlit --server.baseUrlPath $BASE_PATH, Next basePath), or takes strip_prefix: true with relative "
    "links. start waits until the port answers; `serve_status` reads its logs. Publishing an app is the "
    "user's own step in the panel. Whether ECH0 starts it again by itself is the power mode the user sets "
    "in Settings › Artifacts; a new command turns that off."
)

ESQUEMA = {
    "type": "object",
    "properties": {
        "action": {"type": "string", "enum": ["start", "stop", "restart"]},
        "name": {"type": "string", "description": "The app's name and path: /app/<name>/"},
        "command": {"type": "string", "description": "Shell command that starts the server (start)"},
        "cwd": {"type": "string", "description": "Folder to run it in (start). Default: a new ECH0 artifact folder named after the app"},
        "port": {"type": "integer", "description": "Port it listens on. Default: a free one, in $PORT"},
        "strip_prefix": {"type": "boolean", "description": "Remove /app/<name> before passing requests on"},
    },
    "required": ["action"],
}

TOOL = types.Tool(
        name="serve",
        description=DESCRIPCION,
        inputSchema=ESQUEMA,
        # Open world and destructive: `start` runs whatever command it is given, `stop` and `restart` end processes.
        annotations=types.ToolAnnotations(
            title="Start or stop a web app", readOnlyHint=False, destructiveHint=True,
            idempotentHint=False, openWorldHint=True,
        ),
    )
