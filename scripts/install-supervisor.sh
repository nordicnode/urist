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
# Usage:
#   bash scripts/install-supervisor.sh [--install-only]
#     Install the VM's system units under /etc. Must run as root.
#   bash scripts/install-supervisor.sh --user [--dry-run]
#     Install the local machine's user units under
#     ${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user, reload the
#     user manager, and enable urist-stack.target. This path never
#     stops a running stack and needs no root. It refuses a checkout
#     other than $HOME/urist: the units reference that path, and a
#     worktree is not a complete runtime (.venv / third_party are
#     absent). --dry-run prints every source/destination pair and
#     runs no systemctl command.
# Safe to re-run: install is idempotent, and if the system units
# already own the processes the handover is a no-op.
set -euo pipefail

HARNESS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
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
INSTALL_ONLY=0
MODE=system
DRY_RUN=0
for arg in "$@"; do
  case "$arg" in
    --install-only) INSTALL_ONLY=1 ;;
    --user) MODE=user ;;
    --dry-run) DRY_RUN=1 ;;
    *)
      echo "install-supervisor: unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done
if [[ "$DRY_RUN" == "1" && "$MODE" != "user" ]]; then
  echo "install-supervisor: --dry-run is only supported with --user" >&2
  exit 2
fi

# Local-machine path: the stack runs as user units, so install the
# user-unit source set instead of the VM's /etc/systemd/system units.
# It never performs the system-mode handover (that would kill the
# live stack); it only installs and enables the target.
if [[ "$MODE" == "user" ]]; then
  # The units reference %h/urist, so the checkout being installed
  # must be the same tree that path resolves to. Compare physical
  # paths: a symlinked checkout is fine, a worktree or renamed
  # checkout is refused (its units would point at another tree).
  home_repo="$(cd "$HOME/urist" 2>/dev/null && pwd -P || true)"
  if [[ -z "$home_repo" || "$HARNESS" != "$home_repo" ]]; then
    echo "install-supervisor: --user must run from the checkout at $HOME/urist" >&2
    echo "install-supervisor: resolved: ${home_repo:-<missing>}; this checkout is $HARNESS" >&2
    exit 2
  fi
  UNIT_DIR="${URIST_USER_UNIT_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user}"
  TARGET_UNIT="$HARNESS/systemd/user/urist-stack.target"
  if [[ ! -f "$TARGET_UNIT" ]]; then
    echo "install-supervisor: missing user unit source: $TARGET_UNIT" >&2
    exit 2
  fi
  # The target's Wants= is the one owner of the user service list.
  if ! read -r -a USER_UNITS <<< "$(sed -n 's/^Wants=//p' "$TARGET_UNIT")"; then
    echo "install-supervisor: user target has no Wants= list: $TARGET_UNIT" >&2
    exit 2
  fi
  if [[ "${#USER_UNITS[@]}" -eq 0 ]]; then
    echo "install-supervisor: user target has an empty Wants= list: $TARGET_UNIT" >&2
    exit 2
  fi
  USER_UNITS+=(urist-stack.target)
  # Validate every source before creating or writing anything: a
  # missing unit must fail before a partial install, not halfway
  # through a copy loop.
  for unit in "${USER_UNITS[@]}"; do
    if [[ ! -f "$HARNESS/systemd/user/$unit" ]]; then
      echo "install-supervisor: missing user unit source: $HARNESS/systemd/user/$unit" >&2
      exit 2
    fi
  done
  if [[ "$DRY_RUN" == "1" ]]; then
    echo "install-supervisor: user dry run — nothing will be written"
    echo "install-supervisor: unit dir: $UNIT_DIR"
    for unit in "${USER_UNITS[@]}"; do
      echo "  $UNIT_DIR/$unit <- $HARNESS/systemd/user/$unit"
    done
    echo "install-supervisor: would run: systemctl --user daemon-reload"
    echo "install-supervisor: would run: systemctl --user enable urist-stack.target"
    exit 0
  fi
  if ! mkdir -p "$UNIT_DIR"; then
    echo "install-supervisor: cannot create user unit dir: $UNIT_DIR" >&2
    exit 2
  fi
  if [[ ! -w "$UNIT_DIR" ]]; then
    echo "install-supervisor: user unit dir is not writable: $UNIT_DIR" >&2
    exit 2
  fi
  for unit in "${USER_UNITS[@]}"; do
    cp "$HARNESS/systemd/user/$unit" "$UNIT_DIR/$unit"
  done
  systemctl --user daemon-reload
  systemctl --user enable urist-stack.target >/dev/null
  echo "install-supervisor: user units installed in $UNIT_DIR; urist-stack.target enabled"
  exit 0
fi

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
systemctl daemon-reload
systemctl enable urist-stack.target >/dev/null
echo "install-supervisor: units installed, urist-stack.target enabled"

if [[ "$INSTALL_ONLY" == "1" ]]; then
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
    echo "install-supervisor: stack already supervised; nothing to hand over"
    systemctl status urist-stack.target --no-pager | head -5
    exit 0
  fi
  echo "install-supervisor: target active but ${#non_active[@]} unit(s) not active: ${non_active[*]} — repairing in place"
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
"$HARNESS/.venv/bin/python" "$HARNESS/scripts/dfh.py" stop --state-dir /home/hatch/.config/df-agent-harness-scratch-s2 || true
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
HANDOVER_GUARD_CMD="${URIST_HANDOVER_GUARD_CMD:-$HARNESS/.venv/bin/python $HARNESS/scripts/supervisor/handover_guard.py --check --df-dir $HARNESS/third_party/df_47_05 --state-dir /home/hatch/.config/df-agent-harness-scratch-s2}"
# shellcheck disable=SC2086  # intentional word-splitting: the seam is a command line
if ! $HANDOVER_GUARD_CMD; then
  echo "install-supervisor: not starting the target; clear the conflicting processes first" >&2
  exit 4
fi

# 5. Start the supervised stack and wait for the daemon to answer.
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
