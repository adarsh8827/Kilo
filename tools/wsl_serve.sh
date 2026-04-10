#!/usr/bin/env bash
# Run API + Streamlit from WSL (bind 0.0.0.0 for LAN access).
# Usage (inside WSL):  bash tools/wsl_serve.sh
# Or from Windows:      wsl bash /mnt/e/AnyhtonLLM/CodeGraphh/tools/wsl_serve.sh
#
# Requires Python >= 3.10 in WSL (default `python3` on older Ubuntu may be 3.8).
set -eu
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONPATH="$ROOT"
VEN="$ROOT/.venv"

pick_py() {
  for cmd in python3.12 python3.11 python3.10 python3; do
    if command -v "$cmd" >/dev/null 2>&1; then
      if "$cmd" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        echo "$cmd"
        return 0
      fi
    fi
  done
  return 1
}

if ! PY_CMD="$(pick_py)"; then
  echo "No Python 3.10+ found in PATH. Install e.g.: sudo apt update && sudo apt install -y python3.11-venv"
  exit 1
fi
echo "Using $($PY_CMD --version) ($PY_CMD)"

need_venv=1
if [[ -x "$VEN/bin/python" ]]; then
  if "$VEN/bin/python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
    need_venv=0
  else
    echo "Removing old venv (Python < 3.10): $VEN"
    rm -rf "$VEN"
  fi
fi
if [[ "$need_venv" -eq 1 ]]; then
  echo "Creating venv at $VEN ..."
  "$PY_CMD" -m venv "$VEN"
fi
# shellcheck source=/dev/null
source "$VEN/bin/activate"
python -m pip install -q -U pip wheel
python -m pip install -q -e "."

for p in 8004 8501; do
  fuser -k "${p}/tcp" 2>/dev/null || true
done
sleep 1

nohup python -m uvicorn ui.api:app --host 0.0.0.0 --port 8004 >>/tmp/codegraph_uvicorn.log 2>&1 &
UV_PID=$!
nohup streamlit run ui/streamlit_app.py --server.address 0.0.0.0 --server.port 8501 --server.headless true >>/tmp/codegraph_streamlit.log 2>&1 &
ST_PID=$!
echo "Started uvicorn PID=${UV_PID}  streamlit PID=${ST_PID}"
echo "Logs: /tmp/codegraph_uvicorn.log  /tmp/codegraph_streamlit.log"
sleep 4
curl -sS "http://127.0.0.1:8004/health" && echo
_wsl_ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "API:    http://127.0.0.1:8004   (LAN: http://${_wsl_ip}:8004 if firewall/routing allows)"
echo "UI:     http://127.0.0.1:8501   (LAN: http://${_wsl_ip}:8501)"
