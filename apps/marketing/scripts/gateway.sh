#!/usr/bin/env bash
# Modified by SuperMarketing contributors. See NOTICE for changes and upstream terms.
set -euo pipefail

# Compatibility entrypoint. A port is a destination, never proof of ownership.
PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_ROOT"
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
PYTHON=python3
if [ -x "$PROJECT_ROOT/.venv/bin/python" ]; then PYTHON="$PROJECT_ROOT/.venv/bin/python"; fi
GATEWAY_PORT="$("$PYTHON" -B -c 'from easel.gateway_endpoint import resolve_gateway_port; print(resolve_gateway_port())' | tail -n 1)" || true
if ! [[ "$GATEWAY_PORT" =~ ^[0-9]+$ ]]; then
    echo "[easel] 无法解析 gateway 端口，请检查 Python 和项目路径。" >&2
    exit 1
fi
export OPENCLAW_GATEWAY_PORT="$GATEWAY_PORT"
export EASEL_ROOT="$PROJECT_ROOT"
export http_proxy="${http_proxy:-${EASEL_PROXY:-}}"
export https_proxy="${https_proxy:-${EASEL_PROXY:-}}"
export no_proxy="${no_proxy:-localhost,127.0.0.1,*.xiaohongshu.com}"

case "${1:-status}" in
    start|restart)
        if [[ -n "${EASEL_RAW_STREAM_PATH:-}" ]]; then
            umask 077
            export OPENCLAW_RAW_STREAM=1
            export OPENCLAW_RAW_STREAM_PATH="$EASEL_RAW_STREAM_PATH"
        fi
        ;;
    stop|status) ;;
    logs)
        file="$("$PYTHON" -B -m easel.compat_service gateway log-path "$GATEWAY_PORT")"
        exec tail -f "$file" ;;
    *) echo "Usage: $0 {start|stop|restart|status|logs}" >&2; exit 1 ;;
esac
exec "$PYTHON" -B -m easel.compat_service gateway "${1:-status}" "$GATEWAY_PORT"
