#!/usr/bin/env bash
# recover.sh — rebuild the DF harness environment after a VM replacement.
#
# What survives a VM replacement: the home dir (~), so all code, docs,
# world saves and fixtures in ~/workspace/df-agent-harness survive.
# What does NOT survive: apt-installed packages, /tmp, and running
# processes (Xvfb, DF). This script restores all three and verifies the
# result. Safe to re-run: installs are idempotent and Xvfb/DF are only
# started when not already running.
#
# Usage: bash scripts/recover.sh   (run from anywhere; it cds as needed)
# Do NOT run while a live DF session holds unsaved progress you care
# about — this script never kills DF, but if DF is already running it
# leaves it alone entirely.
set -euo pipefail

# Path-relative (2026-11-27, review step 10): the harness dir is
# derived from this script's own location, not hardcoded to
# ~/workspace/df-agent-harness — a fresh clone anywhere else must
# work, run from any cwd.
HARNESS="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DF="$HARNESS/third_party/df_47_05"
mkdir -p "$HARNESS/logs"

# A Dwarf_Fortress process is the MAIN one only when its cwd is
# $DF (third_party/df_47_05). A bare pgrep matches the tracks'
# scratch DFs too (2026-12-04: two scratch DFs made this step
# skip the main DF launch and the RPC check failed) — same class
# as the bare-pkill rule in AGENTS.md.
_main_df_running() {
  local pid cwd
  for pid in $(pgrep -x Dwarf_Fortress 2>/dev/null); do
    cwd="$(readlink /proc/$pid/cwd 2>/dev/null || true)"
    if [ "$cwd" = "$DF" ]; then
      return 0
    fi
  done
  return 1
}

# 1. System packages. Every one of these vanishes on VM replacement.
#    (xvfb is listed explicitly: SETUP.md's apt lines omitted it and it
#    only survived the last replacement because the base image had it.)
#    Non-fatal (2026-11-26): after a cell reboot apt is locked by the
#    system package replay for ~20 min; a locked apt must not abort
#    the recovery — the deblibs/tools fallbacks below cover the wait.
#
#    Proxy + bound (2026-12-11): on this VM /etc/apt/apt.conf.d
#    points apt at the egress proxy WITHOUT credentials, while
#    the working proxy (with auth) lives only in the environment
#    — and sudo strips it. A bare `sudo apt-get update` therefore
#    sat retrying the unauthenticated proxy for >7 min at resume
#    and had to be killed, blocking recovery before the deblibs
#    fallback that already sufficed. Fix at the root: hand apt
#    the environment proxy through a 0600 temp config file
#    (never argv, never echoed — the URL carries credentials),
#    cap apt's own network/lock waits, and bound the whole step
#    with timeout(1) so recovery always proceeds to the
#    fallbacks. Timeouts are overridable for tests/operators:
#    URIST_APT_UPDATE_TIMEOUT_S / URIST_APT_INSTALL_TIMEOUT_S.
_apt_get() {
  local bound="$1"; shift
  local http_proxy_val="${http_proxy:-${HTTP_PROXY:-}}"
  local https_proxy_val="${https_proxy:-${HTTPS_PROXY:-$http_proxy_val}}"
  local conf=""
  local -a apt_args=(
    -o Acquire::Retries=1
    -o Acquire::http::Timeout=15
    -o Acquire::https::Timeout=15
    -o DPkg::Lock::Timeout=10
  )
  # A proxy value with a quote/backslash/newline cannot be
  # written into apt config safely; skip the override (apt
  # then uses its configured proxy) rather than mangle it.
  case "$http_proxy_val$https_proxy_val" in
    *'"'*|*'\'*|*$'\n'*) http_proxy_val=""; https_proxy_val="" ;;
  esac
  if [ -n "$http_proxy_val" ] || [ -n "$https_proxy_val" ]; then
    conf="$(mktemp)"
    chmod 600 "$conf"
    {
      [ -n "$http_proxy_val" ] && \
        printf 'Acquire::http::Proxy "%s";\n' "$http_proxy_val"
      [ -n "$https_proxy_val" ] && \
        printf 'Acquire::https::Proxy "%s";\n' "$https_proxy_val"
    } > "$conf"
    apt_args=(-c "$conf" "${apt_args[@]}")
  fi
  local rc=0
  timeout --kill-after=10s "${bound}s" \
    sudo apt-get "${apt_args[@]}" "$@" || rc=$?
  [ -n "$conf" ] && rm -f "$conf"
  return "$rc"
}

# Test seam: sourcing with URIST_RECOVER_SOURCE_ONLY=1 defines
# the helpers above and stops before any recovery step runs.
if [[ "${URIST_RECOVER_SOURCE_ONLY:-}" == "1" ]]; then
  return 0 2>/dev/null || exit 0
fi

if ! _apt_get "${URIST_APT_UPDATE_TIMEOUT_S:-90}" update -qq 2>/dev/null; then
  echo "apt update failed/timed out (locked by the system replay, or proxy unreachable?) — continuing with cached libs"
fi
if ! _apt_get "${URIST_APT_INSTALL_TIMEOUT_S:-180}" install -y xvfb x11-apps imagemagick xdotool \
  libsdl1.2debian libsdl-image1.2 libsdl-ttf2.0-0 libgtk2.0-0t64 \
  libglu1-mesa libgl1 2>/dev/null; then
  echo "apt install failed/timed out (locked?) — continuing with cached libs"
fi

# 1a. xdotool fallback (2026-11-26): if apt could not install
#     it, extract the already-cached .debs into scratch/tools.
#     Idempotent. Consumers (ui.py, shot.sh, dfh.py) resolve bare
#     `xdotool` via PATH, so source scratch/tools-env.sh (or
#     export its PATH/LD_LIBRARY_PATH) before driving the game.
if ! command -v xdotool >/dev/null 2>&1; then
  TOOLS="$HARNESS/scratch/tools"
  mkdir -p "$TOOLS"
  for spec in "xdotool_:xdotool" "libxdo3_:libxdo3" \
              "libxtst6_:libxtst6" "libimlib2t64_:libimlib2"; do
    deb="${spec%%:*}"; dir="${spec##*:}"
    f=$(ls /var/cache/apt/archives/${deb}*.deb 2>/dev/null | head -1 || true)
    # A missing cached deb must not abort the recovery (set -e
    # turns the failed ls into an exit 2): the extracted libs may
    # already exist from a previous run, and apt installs the
    # package system-wide later anyway. Observed 2026-11-27: the
    # libgl1 deb was absent from the cache and killed recover.sh
    # twice at the deblibs step, before DF ever launched.
    if [ -n "$f" ]; then
      dpkg-deb -x "$f" "$TOOLS/$dir" 2>/dev/null || true
    fi
  done
  cat > "$TOOLS-env.sh" <<EOF
# Sourced by callers that drive DF while apt packages are missing
# (post-reboot, before the system replay restores them).
export PATH="$TOOLS/xdotool/usr/bin:\$PATH"
export LD_LIBRARY_PATH="$TOOLS/libxdo3/usr/lib/x86_64-linux-gnu:$TOOLS/libxtst6/usr/lib/x86_64-linux-gnu:$TOOLS/libimlib2/usr/lib/x86_64-linux-gnu\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
EOF
  echo "xdotool missing system-wide; extracted to $TOOLS (source $TOOLS-env.sh)"
fi

# 1b. Autosave (2026-11-26): a VM replacement wiped ~2 months of play
#     because the fort had never saved. The setting lives in d_init.txt
#     (NOT init.txt). Idempotent: only rewrites the two tokens.
#     LP-22 (2026-11-29): AUTOSAVE must be NONE, not SEASONAL — DF's
#     own save path crashes this DF (4 deaths 2026-11-29, incl. one
#     6 min after a successful seasonal autosave), and the harness
#     saves on demand instead (daemon stop-time quicksave -> dated
#     backup). recover.sh MUST NOT flip this back to SEASONAL: the
#     #24 replacement did exactly that, re-arming the crash it was
#     recovering from.
DINIT="$DF/data/init/d_init.txt"
if [ -f "$DINIT" ]; then
  sed -i 's/\[AUTOSAVE:SEASONAL\]/[AUTOSAVE:NONE]/' "$DINIT"
  sed -i 's/\[AUTOSAVE:YEARLY\]/[AUTOSAVE:NONE]/' "$DINIT"
  sed -i 's/\[AUTOBACKUP:NO\]/[AUTOBACKUP:YES]/' "$DINIT"
fi

# 2. Virtual display :99. Log goes to the workspace, not /tmp, so it
#    survives the next replacement. Check for :99 specifically —
#    the gen display :97 may already be up and must not count as
#    ":99 running" (2026-11-28: :97 being up made this step skip
#    :99, so the DF launched on DISPLAY=:99 died with no display).
if ! pgrep -f "Xvfb :99( |$)" >/dev/null; then
  Xvfb :99 -screen 0 1024x768x24 >"$HARNESS/logs/xvfb99.log" 2>&1 &
else
  echo "Xvfb :99 already running, leaving it alone"
fi

# 3. DF + DFHack. Always launch with ./dfhack (loads DFHack), never ./df.
#    The world save (data/save/region1) lives in the workspace and survives.
#    Fallback (2026-11-26): after a VM replacement the apt step above can
#    sit queued behind the system package replay for ~20 min while the
#    SDL/GTK libs are still missing. If libSDL is not installed by then,
#    extract the already-cached .debs into scratch/deblibs and launch DF
#    with that LD_LIBRARY_PATH instead of waiting — DF only needs the
#    six libs, and the replay installs them system-wide later anyway.
#    The package list is the bash-side copy of DEBLIB_PACKAGES in
#    src/dfagent_harness/deblibs.py (the canonical list — bash
#    cannot import it, so keep the two in sync). Both the extraction
#    loop and the LD_LIBRARY_PATH below are built from this one
#    variable, so they cannot drift apart the way two hand-written
#    copies did (2026-12-04: a stale ldpath file omitted libglu1-mesa
#    + libgl1 and a relaunch died on libGLU.so.1).
if ! ldconfig -p 2>/dev/null | grep -q libSDL-1.2.so.0; then
  DEBLIBS="$HARNESS/scratch/deblibs"
  DEBLIB_PKGS="libsdl1.2debian libsdl-image1.2 libsdl-ttf2.0-0 libgtk2.0-0t64 libglu1-mesa libgl1"
  mkdir -p "$DEBLIBS"
  for deb in $DEBLIB_PKGS; do
    f=$(ls /var/cache/apt/archives/${deb}_*.deb 2>/dev/null | head -1 || true)
    # Same as step 1a above: a missing cached deb (libgl1,
    # 2026-11-27) must not abort the recovery under set -e.
    if [ -n "$f" ]; then
      dpkg-deb -x "$f" "$DEBLIBS/$deb" 2>/dev/null || true
    fi
  done
  _ld=""
  for pkg in $DEBLIB_PKGS; do
    _d="$DEBLIBS/$pkg/usr/lib/x86_64-linux-gnu"
    if [ -d "$_d" ]; then
      _ld="${_ld:+$_ld:}$_d"
    fi
  done
  if [ -n "$_ld" ]; then
    export LD_LIBRARY_PATH="$_ld${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  fi
  echo "libsdl missing system-wide; using extracted libs from $DEBLIBS"
fi
if ! _main_df_running; then
  cd "$DF"
  export TERM=xterm
  DISPLAY=:99 ./dfhack >"$HARNESS/logs/dfhack.log" 2>&1 &
  cd "$HARNESS"
else
  echo "Main Dwarf_Fortress already running, leaving it alone"
fi

# 4. Verify: wait for the DFHack remote server (TCP 5000), then run the
#    RPC smoke test against the live game.
for i in $(seq 1 30); do
  if (exec 3<>/dev/tcp/127.0.0.1/5000) 2>/dev/null; then
    break
  fi
  sleep 2
done
"$HARNESS/.venv/bin/python" "$HARNESS/scripts/rpc_smoke.py" --port 5000
echo "RECOVER-OK: DF 0.47.05 + DFHack up, RPC on port 5000"

# 5. Boot supervisor (2026-11-27): install the systemd units so the
#    stack comes back on the next reboot without a human. Best effort
#    only — never fails the recovery. --install-only: the manual stack
#    above keeps running until the next boot, when the units take over
#    cleanly. After a VM replacement, re-run install-supervisor.sh
#    (without --install-only) to hand the stack to systemd: the
#    target is inactive there, so the script takes the handover path
#    (stops the manual stack, starts the target). Never start
#    urist-stack.target directly while manual processes are alive —
#    that launches a second DF and leaves a mixed state the old
#    script could not repair (VG-9, 2026-11-29: df-main failed on
#    start-limit-hit while the target still read active). If the
#    target is already active but a unit has failed, re-running
#    install-supervisor.sh now repairs just that unit in place
#    instead of handing over — that is the recovery path for a
#    partially-failed supervised stack, not the handover path.
if [[ -f "$HARNESS/scripts/install-supervisor.sh" ]]; then
  bash "$HARNESS/scripts/install-supervisor.sh" --install-only || true
fi
