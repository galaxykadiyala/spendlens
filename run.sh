#!/usr/bin/env bash
# SpendLens one-command run: preflight, build the frontend if needed, then
# serve the API + built dashboard from a single uvicorn process.
#
#   ./run.sh            # http://127.0.0.1:8000
#   ./run.sh --rebuild  # force a fresh frontend build first
#   PORT=9000 ./run.sh  # override host/port (HOST/PORT env vars)
#
# For development with hot reload, keep using the two-terminal flow
# (uvicorn --reload + `npm run dev`); see README "Run".
set -euo pipefail

cd "$(dirname "$0")"

REBUILD=0
for arg in "$@"; do
  case "$arg" in
    --rebuild) REBUILD=1 ;;
    -h|--help)
      sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo "Unknown option: $arg (try --help)" >&2
      exit 2
      ;;
  esac
done

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"

# --- Preflight: Python >= 3.11 -------------------------------------------------
# Prefer an existing venv, then $PYTHON, then python3.
if [ -x "venv/bin/python" ]; then
  PYTHON_BIN="venv/bin/python"
elif [ -n "${PYTHON:-}" ]; then
  PYTHON_BIN="$PYTHON"
else
  PYTHON_BIN="python3"
fi

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1 && [ ! -x "$PYTHON_BIN" ]; then
  echo "error: Python not found ('$PYTHON_BIN'). Install Python 3.11+ first." >&2
  exit 1
fi

if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "error: SpendLens needs Python 3.11+ (found $("$PYTHON_BIN" --version 2>&1))." >&2
  echo "Create the venv with a newer interpreter, e.g.:" >&2
  echo "  python3.11 -m venv venv && source venv/bin/activate" >&2
  echo "  pip install -r requirements.txt" >&2
  exit 1
fi

# Backend dependencies: guide, don't silently install into a random env.
if ! "$PYTHON_BIN" -c 'import fastapi, uvicorn' >/dev/null 2>&1; then
  echo "error: backend dependencies are not installed for $PYTHON_BIN." >&2
  echo "Set them up once, then re-run ./run.sh:" >&2
  echo "  python3 -m venv venv && source venv/bin/activate" >&2
  echo "  pip install -r requirements.txt" >&2
  exit 1
fi

# --- Config: .env is optional (sensible defaults), just point at the example --
if [ ! -f ".env" ]; then
  echo "note: no .env found — continuing with defaults (monthly income etc.)."
  echo "      To customize: cp .env.example .env   # then edit .env"
fi

# --- Frontend build (only when needed) ----------------------------------------
# Rebuild when forced, when dist is missing, or when any frontend source /
# config is newer than the built index.html. Without the staleness check,
# `git pull && ./run.sh` silently serves the previous build forever --
# new markup with old compiled CSS (e.g. dark-theme text on light cards).
FRONTEND_STALE=0
if [ -f "frontend/dist/index.html" ]; then
  if [ -n "$(find frontend/src frontend/index.html frontend/tailwind.config.js \
      frontend/postcss.config.js frontend/vite.config.js frontend/package.json \
      -newer frontend/dist/index.html -print -quit 2>/dev/null)" ]; then
    FRONTEND_STALE=1
    echo "note: frontend sources are newer than frontend/dist -- rebuilding."
  fi
fi
if [ "$REBUILD" -eq 1 ] || [ "$FRONTEND_STALE" -eq 1 ] || [ ! -f "frontend/dist/index.html" ]; then
  if ! command -v node >/dev/null 2>&1 || ! command -v npm >/dev/null 2>&1; then
    echo "error: Node.js 18+ and npm are required to build the frontend," >&2
    echo "and frontend/dist is missing. Install Node from https://nodejs.org" >&2
    echo "(once dist/ is built, ./run.sh no longer needs Node)." >&2
    exit 1
  fi
  NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]')"
  if [ "$NODE_MAJOR" -lt 18 ]; then
    echo "error: Node.js 18+ is required to build the frontend (found $(node --version))." >&2
    exit 1
  fi
  echo "Building frontend (frontend/dist)..."
  (
    cd frontend
    if [ ! -d node_modules ]; then
      # Reproducible install when a lockfile exists.
      if [ -f package-lock.json ]; then npm ci; else npm install; fi
    fi
    npm run build
  )
fi

# --- Port: if the requested port is busy (e.g. a previous server is still
# running), pick the next free one instead of crashing in uvicorn. --------
FREE_PORT="$("$PYTHON_BIN" - "$HOST" "$PORT" <<'PYEOF'
import socket
import sys

host, start = sys.argv[1], int(sys.argv[2])
for port in range(start, start + 50):
    with socket.socket() as sock:
        try:
            sock.bind((host, port))
        except OSError:
            continue
    print(port)
    break
else:
    print("")
PYEOF
)"
if [ -z "$FREE_PORT" ]; then
  echo "error: no free port found near ${PORT} on ${HOST}." >&2
  echo "Stop the process using it, or choose another: PORT=9000 ./run.sh" >&2
  exit 1
fi
if [ "$FREE_PORT" != "$PORT" ]; then
  echo "note: port ${PORT} is already in use (is SpendLens already running?)"
  echo "      using port ${FREE_PORT} instead."
  PORT="$FREE_PORT"
fi

echo "SpendLens running at http://${HOST}:${PORT}  (Ctrl-C to stop)"
SPENDLENS_SERVE_FRONTEND=1 exec "$PYTHON_BIN" -m uvicorn backend.main:app \
  --host "$HOST" --port "$PORT"
