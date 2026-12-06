#!/bin/bash
# window-poller.sh — poll X window state on one display, append to a log.
# Usage: window-poller.sh <display> <logfile>
# Every 0.5s logs: timestamp, all Dwarf_Fortress-class windows with
# geometry, and the full --onlyvisible set (a window is mapped iff it
# appears in the visible set). Read-only: never sends keys.
DISPLAY_ARG="$1"
LOG="$2"
export DISPLAY="$DISPLAY_ARG"
while true; do
  ts=$(date -u +%H:%M:%S.%3N)
  vis=$(xdotool search --onlyvisible --class ".*" 2>/dev/null | tr '\n' ',' )
  {
    echo "[$ts] visible=$vis"
    for w in $(xdotool search --class Dwarf_Fortress 2>/dev/null); do
      geo=$(xdotool getwindowgeometry --shell "$w" 2>/dev/null | tr '\n' ' ')
      echo "[$ts] win $w $geo"
    done
  } >> "$LOG"
  sleep 0.5
done
