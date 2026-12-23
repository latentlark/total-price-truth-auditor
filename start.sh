#!/bin/bash
# Start a virtual display so Chromium can run headed, then start the Actor.
if command -v xvfb-run >/dev/null 2>&1; then
  export TPA_HEADED=1
  exec xvfb-run -a --server-args="-screen 0 1366x900x24" python3 -m src
fi
export TPA_HEADED=0
exec python3 -m src
