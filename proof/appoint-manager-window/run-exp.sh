#!/bin/bash
# run-exp.sh — one window-collapse experiment on scratch :98.
# Usage: run-exp.sh <supervised|manual> <logfile>
# Polls :98 windows (0.5s) + RPC 5001 focus (1s) while (re)launching
# the scratch DF (m2-embark/df, region5) the given way. Leaves the DF
# running; stops the pollers. Read-only w.r.t. the live fort.
set -u
MODE="$1"; LOG="$2"
SCRATCH_DF=/home/mikey/urist/scratch/m2-embark/df
cd /home/mikey/urist-worktrees/appoint-manager-window
rm -f "$LOG"
./window-poller.sh :98 "$LOG" &
WP=$!
/home/mikey/urist/.venv/bin/python focus-poller.py 5001 "$LOG" &
FP=$!
sleep 2
if [ "$MODE" = supervised ]; then
  systemctl --user restart urist-df-scratch.service
else
  systemctl --user stop urist-df-scratch.service
  sleep 3
  # A manually-launched DF is NOT owned by the unit, so the stop
  # above does not kill it: kill any DF in the scratch dir by
  # pid+cwd (never a bare pkill) before relaunching, or two DFs
  # fight for RPC 5001 and the reload talks to the wrong one.
  for p in $(pgrep -x Dwarf_Fortress); do
    if [ "$(readlink /proc/$p/cwd 2>/dev/null)" = "$SCRATCH_DF" ]; then
      echo "run-exp: killing stray scratch DF $p"
      kill -9 "$p"
    fi
  done
  sleep 2
  cd /home/mikey/urist
  /home/mikey/urist/.venv/bin/python -u scratch/reload_scratch.py 2>&1 | tee /tmp/amw-manual-reload.log
  cd /home/mikey/urist-worktrees/appoint-manager-window
fi
sleep 150
kill $WP $FP 2>/dev/null
wait 2>/dev/null
echo "EXP-DONE mode=$MODE log=$LOG lines=$(wc -l < "$LOG")"
