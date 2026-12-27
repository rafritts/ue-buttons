#!/usr/bin/env bash
# Deploy the ue-buttons 2.0 runtime into a UE project's Content/Python.
#
# Project resolution order:
#   1. UE_PROJECT_DIR environment variable (if set)
#   2. Auto-detected from the live UE editor over Remote Control (localhost:30010)
#   3. Fallback default: /mnt/c/Users/anvil/Documents/Unreal Projects/UEButtons
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
PROJECT="${UE_PROJECT_DIR:-}"

if [[ -z "$PROJECT" ]]; then
  HOST="${UE_RC_HOST:-127.0.0.1}"
  PORT="${UE_RC_PORT:-30010}"
  DETECTED="$(python3 - "$HOST" "$PORT" <<'EOF' 2>/dev/null || true
import json, re, sys, urllib.request
host, port = sys.argv[1], sys.argv[2]
body = json.dumps({
    "objectPath": "/Script/PythonScriptPlugin.Default__PythonScriptLibrary",
    "functionName": "ExecutePythonCommandEx",
    "parameters": {
        "PythonCommand": "import unreal; print('UEB_PROJ>>>' + unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_dir()))",
        "PythonCommandExecutionMode": "ExecuteStatement",
    },
}).encode()
req = urllib.request.Request(
    f"http://{host}:{port}/remote/object/call",
    data=body, headers={"Content-Type": "application/json"}, method="PUT",
)
resp = json.load(urllib.request.urlopen(req, timeout=3))
out = "".join(l.get("Output", "") for l in resp.get("LogOutput", []))
for line in out.splitlines():
    if line.startswith("UEB_PROJ>>>"):
        win = line[len("UEB_PROJ>>>"):].strip().rstrip("/\\")
        m = re.match(r"^([A-Za-z]):[\\/](.*)$", win)
        if m:
            drive = m.group(1).lower()
            rest = m.group(2).replace("\\", "/")
            print(f"/mnt/{drive}/{rest}")
        else:
            print(win)
        break
EOF
)"
  if [[ -n "$DETECTED" && -d "$DETECTED" ]]; then
    PROJECT="$DETECTED"
    echo "auto-detected live UE project: $PROJECT"
  else
    PROJECT="/mnt/c/Users/anvil/Documents/Unreal Projects/UEButtons"
  fi
fi

DEST="$PROJECT/Content/Python"
if [[ ! -d "$PROJECT" ]]; then
  echo "UE project not found at: $PROJECT" >&2
  echo "Set UE_PROJECT_DIR=/path/to/Project or start UE with Remote Control on :30010." >&2
  exit 1
fi

mkdir -p "$DEST/ue_buttons"
rm -rf "$DEST/ue_buttons"
cp -r "$REPO/runtime/ue_buttons" "$DEST/ue_buttons"
find "$DEST/ue_buttons" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
if [[ -f "$REPO/runtime/init_unreal.py" ]]; then
  cp "$REPO/runtime/init_unreal.py" "$DEST/init_unreal.py"
fi

echo "synced runtime → $DEST"
find "$DEST/ue_buttons" -name '*.py' | sort | sed "s|$DEST/||"

# Hot-reload the package root inside a live UE editor (if reachable) so added/removed
# submodules take effect immediately without an editor restart.
HOST="${UE_RC_HOST:-127.0.0.1}"
PORT="${UE_RC_PORT:-30010}"
python3 - "$HOST" "$PORT" <<'EOF' 2>/dev/null || true
import json, sys, urllib.request
host, port = sys.argv[1], sys.argv[2]
cmd = (
    "import importlib, sys; "
    "m = sys.modules.get('ue_buttons'); "
    "m is not None and importlib.reload(m); "
    "print('UEB_RELOAD>>>ok')"
)
body = json.dumps({
    "objectPath": "/Script/PythonScriptPlugin.Default__PythonScriptLibrary",
    "functionName": "ExecutePythonCommandEx",
    "parameters": {"PythonCommand": cmd, "PythonCommandExecutionMode": "ExecuteStatement"},
}).encode()
req = urllib.request.Request(
    f"http://{host}:{port}/remote/object/call",
    data=body, headers={"Content-Type": "application/json"}, method="PUT",
)
resp = json.load(urllib.request.urlopen(req, timeout=3))
out = "".join(l.get("Output", "") for l in resp.get("LogOutput", []))
if "UEB_RELOAD>>>ok" in out:
    print("hot-reloaded live ue_buttons package in UE editor")
EOF
