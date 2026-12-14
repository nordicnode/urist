#!/usr/bin/env bash
# install-supervisor.sh — install the Urist systemd supervisor and
# hand the live stack over to it.
#
# The unit files live in the repo (systemd/) so they survive a VM
# replacement; this script copies them to /etc/systemd/system (which
# survives a reboot but NOT a replacement — re-run this script after
# recover.sh on a fresh VM), reloads systemd, and enables
# urist-stack.target so the stack comes up on boot.
#
# Default mode is a handover: it stops the manually started stack
# (daemon via dfh stop, DFs by PID+cwd, Xvfbs by display) and starts
# the target, so the stack ends up supervised with no duplicate
# processes. --install-only installs + enables without touching the
# running processes (used by recover.sh: the manual stack it just
# started keeps running until the next boot, when the units take
# over cleanly).
#
# Step 2 (target already active) is NOT just a no-op (VG-9,
# 2026-11-29): the target can read active while a member unit is
# failed (df-main hit its start limit after a second manual DF was
# launched, and the old target-only check exited 0 repairing
# nothing). So step 2 checks all four units: a healthy stack is a
# no-op, a partially-failed stack is repaired in place (reset-failed
# + start just the non-active units), and only a fully inactive
# target takes the handover path (steps 3-5).
#
# Live-save pointer (2026-12-11): the df-main unit no longer
# pins a save folder; run_df resolves {save} from
# <state-dir>/live-save.json (daemon quicksave / fort_watch
# restore write it; see src/dfagent_harness/save_pointer.py).
# --save <folder> sets that pointer deliberately (validated:
# the folder must exist, and an older-than-newest-backup
# rollback needs --allow-older-save). Without --save, a
# pre-flight resolve runs when the save dir exists and the
# install REFUSES (exit 7) rather than install a supervisor
# that would roll the fort back or refuse at boot. The
# pointer write is timed so a handover's daemon stop-time
# quicksave cannot overwrite a deliberate --save: validation
# happens up front, the write lands just before the units
# start (or, for --install-only / already-healthy, at exit —
# a still-running daemon's next quicksave may then move it,
# which is the live fort progressing, as designed).
#
# Usage: bash scripts/install-supervisor.sh [--install-only]
#          [--save <folder>] [--allow-older-save]
# Must run as root (the runtime user; the whole manual stack runs
# as root too). Safe to re-run: install is idempotent, and if the
# units already own the processes the handover is a no-op.
set -euo pipefail

HARNESS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# The four supervised services (same list as urist-stack.target's
# Wants= and step 5's final check). Keep in sync. The scratch
# units are NOT supervised: they are still copied to /etc by
# step 1 (available for manual use) but the stack neither starts
# nor checks them — see urist-stack.target.
STACK_UNITS=(
  urist-xvfb-main.service
  urist-df-main.service
  urist-daemon.service
  urist-fort-watch.service
)
# Test seams (VG-9): the unit dir and the systemd runtime dir are
# overridable so the offline tests can drive this script with a
# stubbed systemctl/id without touching /etc or the real system.
# Production defaults are unchanged; the root and systemd-is-PID-1
# guards below still run, against these paths.
UNIT_DIR="${URIST_SYSTEMD_UNIT_DIR:-/etc/systemd/system}"
SYSTEMD_RUN_DIR="${URIST_SYSTEMD_RUN_DIR:-/run/systemd/system}"
# Live-save pointer paths (test seams like the two above;
# production defaults are the S2 stack's). There is NO
# hardcoded lineage anchor (2026-12-14): the old
# FALLBACK_SAVE named the retired Mörulethad base while the
# live pointer lineage was gen2-region6-*, so fort_watch
# would have searched a lineage with no backups. Every
# consumer derives the anchor from the pointer
# (save_pointer.derive_lineage_anchor); bootstrap is
# --save <folder>, which writes that pointer.
STATE_DIR="${URIST_STATE_DIR:-/home/hatch/.config/df-agent-harness-scratch-s2}"
SAVE_DIR="${URIST_SAVE_DIR:-$HARNESS/third_party/df_47_05/data/save}"
INSTALL_ONLY=0
REQUESTED_SAVE=""
ALLOW_OLDER_SAVE=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --install-only) INSTALL_ONLY=1; shift ;;
    --save)
      [[ $# -ge 2 ]] || { echo "install-supervisor: --save needs a folder name" >&2; exit 2; }
      REQUESTED_SAVE="$2"; shift 2 ;;
    --allow-older-save) ALLOW_OLDER_SAVE=1; shift ;;
    *) echo "install-supervisor: unknown argument: $1" >&2; exit 2 ;;
  esac
done

# Pointer helper: the resolution/validation logic lives in
# save_pointer.py (unit-tested), never reimplemented in bash.
_pointer() {
  # save_pointer is stdlib-only; fall back to python3 in a
  # checkout whose .venv has not been built yet.
  local py="$HARNESS/.venv/bin/python"
  [[ -x "$py" ]] || py="python3"
  # Direct file, not -m: the package __init__ pulls the
  # whole harness (protobuf etc.); save_pointer is stdlib.
  "$py" "$HARNESS/src/dfagent_harness/save_pointer.py" "$@" \
    --pointer "$STATE_DIR/live-save.json" \
    --save-dir "$SAVE_DIR" \
    --journal-db "$STATE_DIR/journal.db" \
    --dead-saves "$STATE_DIR/dead-saves.txt"
}
# Validate a deliberate --save up front (write deferred, see
# header); without --save, pre-flight the resolve the unit
# will perform. With neither --save nor a pointer there is
# no lineage to derive: if the save dir holds dated backups
# (a real fort exists but none was chosen) REFUSE and name
# --save, rather than install a supervisor that guesses or
# rolls back; a save dir with no dated backups (fresh clone
# / partial / offline tests) installs with a loud warning,
# and run_df/fort_watch refuse at boot until --save sets
# the pointer. A pointer file with a missing save DOES
# pre-flight (and refuses).
if [[ -n "$REQUESTED_SAVE" ]]; then
  _save_args=(set --save "$REQUESTED_SAVE" --check-only)
  [[ "$ALLOW_OLDER_SAVE" == "1" ]] && _save_args+=(--allow-older-save)
  if ! _pointer "${_save_args[@]}"; then
    echo "install-supervisor: refusing --save $REQUESTED_SAVE (see above); nothing installed" >&2
    exit 7
  fi
elif [[ -f "$STATE_DIR/live-save.json" ]]; then
  if ! _pointer resolve; then
    echo "install-supervisor: save resolution refuses (see above); fix the pointer with --save before installing" >&2
    exit 7
  fi
elif compgen -G "$SAVE_DIR/*-[0-9][0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]" >/dev/null; then
  echo "install-supervisor: dated backups exist in $SAVE_DIR but no live-save pointer and no --save; refusing to guess the fort's lineage — re-run with --save <folder>" >&2
  exit 7
else
  echo "install-supervisor: WARNING no live-save pointer yet; df-main/fort-watch will refuse until --save <folder> sets one" >&2
fi
_write_requested_pointer() {
  [[ -n "$REQUESTED_SAVE" ]] || return 0
  local args=(set --save "$REQUESTED_SAVE")
  [[ "$ALLOW_OLDER_SAVE" == "1" ]] && args+=(--allow-older-save)
  if ! _pointer "${args[@]}"; then
    echo "install-supervisor: could not set save pointer to $REQUESTED_SAVE" >&2
    exit 7
  fi
}

if [[ "$(id -u)" != "0" ]]; then
  echo "install-supervisor: must run as root" >&2
  exit 2
fi
if [[ ! -d "$SYSTEMD_RUN_DIR" ]]; then
  echo "install-supervisor: systemd is not PID 1 here; cannot install" >&2
  exit 2
fi

# 1. Install the units.
for unit in urist-xvfb-main urist-xvfb-scratch urist-df-main \
            urist-df-scratch urist-daemon urist-fort-watch urist-stack; do
  cp "$HARNESS/systemd/$unit.service" "$UNIT_DIR/" 2>/dev/null \
    || cp "$HARNESS/systemd/$unit.target" "$UNIT_DIR/"
done
# Scratch disk guard (2026-12-13): weekly DRY-RUN prune report.
# Copied + timer enabled here so the report actually runs;
# the service deletes nothing (no --delete — arming deletion
# is a coordinator decision, see the unit header). Not part
# of the stack target.
cp "$HARNESS/systemd/urist-prune-scratch.service" "$UNIT_DIR/"
cp "$HARNESS/systemd/urist-prune-scratch.timer" "$UNIT_DIR/"
systemctl daemon-reload
systemctl enable urist-stack.target >/dev/null
systemctl enable urist-prune-scratch.timer >/dev/null
echo "install-supervisor: units installed, urist-stack.target enabled"

if [[ "$INSTALL_ONLY" == "1" ]]; then
  _write_requested_pointer
  echo "install-supervisor: --install-only, leaving running processes alone"
  exit 0
fi

# 2. If the target is active, the stack is supervised — but the
# target being active does NOT mean every unit is (VG-9,
# 2026-11-29: df-main went failed on start-limit-hit while the
# target still read active, so the old target-only check exited 0
# and repaired nothing). Check all four units: a healthy stack is
# a no-op, a partially-failed stack is repaired in place
# (reset-failed + start just the non-active units), and only a
# fully inactive target takes the handover path (steps 3-5).
#   - all four active -> no-op, exit 0 (the old correct behavior);
#   - one or more not active (failed / inactive / activating) ->
#     repair just those units in place: reset-failed for the failed
#     ones, then start the non-active ones, then verify all four.
#     Do NOT take the handover path here: step 4 kills the DF by
#     PID+cwd and stops the daemon, which would kill supervised
#     processes that are currently healthy.
#     `start` (not `restart`) is deliberate: on an activating unit
#     it waits for the in-progress start instead of killing it
#     (df-main takes minutes to load), and after reset-failed a
#     failed unit starts cleanly. A start that fails is recorded
#     and the final verify below decides the exit code, so one bad
#     unit does not abort repair of the others.
#   - target NOT active -> fall through to the handover (steps 3-5).
if systemctl is-active --quiet urist-stack.target; then
  non_active=()
  for unit in "${STACK_UNITS[@]}"; do
    if ! systemctl is-active --quiet "$unit"; then
      non_active+=("$unit")
    fi
  done
  if [[ "${#non_active[@]}" == "0" ]]; then
    _write_requested_pointer
    [[ -n "$REQUESTED_SAVE" ]] && echo "install-supervisor: pointer set to $REQUESTED_SAVE; it takes effect on the next df-main restart"
    echo "install-supervisor: stack already supervised; nothing to hand over"
    systemctl status urist-stack.target --no-pager | head -5
    exit 0
  fi
  echo "install-supervisor: target active but ${#non_active[@]} unit(s) not active: ${non_active[*]} — repairing in place"
  _write_requested_pointer
  repair_ok=1
  for unit in "${non_active[@]}"; do
    if systemctl is-failed --quiet "$unit"; then
      echo "install-supervisor: resetting failed $unit"
      systemctl reset-failed "$unit" || repair_ok=0
    fi
    echo "install-supervisor: starting $unit"
    systemctl start "$unit" || repair_ok=0
  done
  if [[ "$repair_ok" == "1" ]] \
      && systemctl is-active --quiet "${STACK_UNITS[@]}"; then
    echo "install-supervisor: REPAIR-OK — all four units active"
    exit 0
  fi
  echo "install-supervisor: repair failed — stack still not fully active:" >&2
  systemctl is-active "${STACK_UNITS[@]}" >&2 || true
  systemctl status "${non_active[@]}" --no-pager >&2 | tail -30 || true
  exit 6
fi

# 3. Refuse the handover while a live run is in progress.
if pgrep -f "m1_driver.py" >/dev/null; then
  echo "install-supervisor: an M1 run is in progress; refusing handover" >&2
  exit 3
fi

# 4. Stop the manual S2 stack: daemon first (clean stop quicksaves
# the fort), then the DF by PID+cwd (never bare pkill), then Xvfb :99.
# The daemon stop names the S2 state dir explicitly: a bare
# `dfh.py stop` targets the default state dir (~/.config/
# df-agent-harness, the retired main fort) and would leave the live
# S2 daemon on 8766 running to fight the supervised one.
# The scratch stack is NOT stopped here — the supervisor does not
# own it, and scratch processes must not block the handover
# (2026-12-03: two tracks' scratch DFs blocked recovery while
# nothing was on :99 / RPC 5000 / 8766).
echo "install-supervisor: stopping the manual stack ..."
"$HARNESS/.venv/bin/python" "$HARNESS/scripts/dfh.py" stop --state-dir "$STATE_DIR" || true
"$HARNESS/.venv/bin/python" -c "
import sys
sys.path.insert(0, '$HARNESS/scripts')
import reload_fort as rf
from pathlib import Path
print('killed main DF:', rf.kill_df(Path('$HARNESS/third_party/df_47_05')))
" || true
pkill -f "Xvfb :99( |$)" 2>/dev/null || true
sleep 2
# Handover guard: do not start the target while a MANUAL
# main-stack process is still alive. The decision lives in
# scripts/supervisor/handover_guard.py (unit-testable): it
# refuses ONLY on a genuine main-stack conflict — a process on
# :99, RPC 5000, or 8766, or a DF/daemon whose cwd/state dir is
# the main stack's — naming the conflicting process. A scratch
# DF, scratch Xvfb, or scratch daemon does not block the
# handover (the old guard refused on ANY Dwarf_Fortress process
# and blocked recovery whenever any track ran scratch DFs), and
# a process whose identity cannot be determined fails closed
# (refuse). Processes under a urist-*.service cgroup are the
# supervisor's own, not manual leftovers, and are ignored.
# Test seam (cf. URIST_SYSTEMD_UNIT_DIR above): the guard
# command is overridable so the offline tests can drive step 4
# with a stub that exits 0/4 without touching live processes.
HANDOVER_GUARD_CMD="${URIST_HANDOVER_GUARD_CMD:-$HARNESS/.venv/bin/python $HARNESS/scripts/supervisor/handover_guard.py --check --df-dir $HARNESS/third_party/df_47_05 --state-dir $STATE_DIR}"
# shellcheck disable=SC2086  # intentional word-splitting: the seam is a command line
if ! $HANDOVER_GUARD_CMD; then
  echo "install-supervisor: not starting the target; clear the conflicting processes first" >&2
  exit 4
fi

# 5. Start the supervised stack and wait for the daemon to answer.
# The deliberate --save pointer lands HERE, after the manual
# daemon's stop-time quicksave, so that quicksave cannot
# overwrite the operator's choice before df-main reads it.
_write_requested_pointer
echo "install-supervisor: starting urist-stack.target ..."
systemctl start urist-stack.target
for i in $(seq 1 150); do
  if curl -sf --max-time 3 http://127.0.0.1:8766/v1/health >/dev/null 2>&1; then
    echo "install-supervisor: daemon healthy"
    break
  fi
  sleep 2
  if [[ "$i" == "150" ]]; then
    echo "install-supervisor: daemon did not become healthy in 5 min" >&2
    systemctl status urist-df-main.service urist-daemon.service \
      --no-pager >&2 | tail -30
    exit 5
  fi
done
systemctl is-active "${STACK_UNITS[@]}"
echo "install-supervisor: HANDOVER-OK — stack is supervised"
