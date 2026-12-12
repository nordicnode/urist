"""Offline tests for scripts/recover.sh's apt step (2026-12-11).

Defect: /etc/apt/apt.conf.d points apt at the egress proxy
WITHOUT credentials; the working (authenticated) proxy lives
only in the environment and sudo strips it, so a bare
`sudo apt-get update` hung >7 min at resume and blocked
recovery before the deblibs fallback. _apt_get must hand apt
the environment proxy via a 0600 temp config (never argv,
never logged — the URL carries credentials), cap apt's
network/lock waits, and bound the whole call with timeout(1).

The script is sourced with URIST_RECOVER_SOURCE_ONLY=1 (its
test seam) with stub sudo/apt-get on PATH; no apt, no DF, no
Xvfb ever runs. The deblibs package-list sync stays pinned
by test_deblibs.py.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "recover.sh"
SECRET_PROXY = "http://user:s3cr3t-value@proxy.example:3128"

_STUB_SUDO = """#!/bin/sh
exec "$@"
"""

# Records argv, and for a -c config: its mode + contents, to
# files named by env. APT_STUB_SLEEP makes it hang (timeout
# test); APT_STUB_EXIT sets its exit code.
_STUB_APT = """#!/bin/sh
echo "$*" >> "$APT_STUB_LOG"
prev=""
for arg in "$@"; do
  if [ "$prev" = "-c" ]; then
    stat -c %a "$arg" > "$APT_STUB_CONF_MODE"
    cat "$arg" > "$APT_STUB_CONF"
  fi
  prev="$arg"
done
[ -n "${APT_STUB_SLEEP:-}" ] && sleep "$APT_STUB_SLEEP"
exit "${APT_STUB_EXIT:-0}"
"""


def _run_apt(tmp_path, call, env_extra=None):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    for name, body in (("sudo", _STUB_SUDO),
                       ("apt-get", _STUB_APT)):
        p = bindir / name
        p.write_text(body)
        p.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = str(bindir) + os.pathsep + env["PATH"]
    env["URIST_RECOVER_SOURCE_ONLY"] = "1"
    env["APT_STUB_LOG"] = str(tmp_path / "apt.log")
    env["APT_STUB_CONF"] = str(tmp_path / "apt.conf")
    env["APT_STUB_CONF_MODE"] = str(tmp_path / "apt.conf.mode")
    for var in ("http_proxy", "https_proxy", "HTTP_PROXY",
                "HTTPS_PROXY"):
        env.pop(var, None)
    env.update(env_extra or {})
    # Source from a copy in tmp so HARNESS/mkdir logs land in
    # tmp, never the repo.
    harness = tmp_path / "harness"
    (harness / "scripts").mkdir(parents=True, exist_ok=True)
    script = harness / "scripts" / "recover.sh"
    script.write_text(SCRIPT.read_text())
    return subprocess.run(
        ["bash", "-c", f'source "$1"; {call}', "bash",
         str(script)],
        capture_output=True, text=True, timeout=30, env=env)


def test_apt_get_passes_env_proxy_via_0600_conf(tmp_path):
    r = _run_apt(tmp_path, "_apt_get 90 update -qq",
                 {"http_proxy": SECRET_PROXY})
    assert r.returncode == 0, r.stderr
    argv_log = (tmp_path / "apt.log").read_text()
    # Credential never in argv, never in output.
    assert "s3cr3t-value" not in argv_log
    assert "s3cr3t-value" not in r.stdout + r.stderr
    # It reaches apt only through the 0600 config file.
    conf = (tmp_path / "apt.conf").read_text()
    assert f'Acquire::http::Proxy "{SECRET_PROXY}";' in conf
    assert f'Acquire::https::Proxy "{SECRET_PROXY}";' in conf
    assert (tmp_path / "apt.conf.mode").read_text().strip() \
        == "600"
    # Network/lock waits are capped.
    assert "Acquire::Retries=1" in argv_log
    assert "Acquire::http::Timeout=15" in argv_log
    assert "DPkg::Lock::Timeout=10" in argv_log
    assert "update -qq" in argv_log


def test_apt_get_no_proxy_no_conf(tmp_path):
    r = _run_apt(tmp_path, "_apt_get 90 update -qq")
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "apt.conf").exists()
    assert "-c " not in (tmp_path / "apt.log").read_text()


def test_apt_get_unsafe_proxy_value_skipped(tmp_path):
    r = _run_apt(tmp_path, "_apt_get 90 update -qq",
                 {"http_proxy": 'http://x"; evil'})
    assert r.returncode == 0, r.stderr
    assert not (tmp_path / "apt.conf").exists()
    assert "evil" not in (tmp_path / "apt.log").read_text()


def test_apt_get_bounded_by_timeout(tmp_path):
    # A hanging apt (the >7 min resume hang) is killed at the
    # bound and returns timeout's 124, so recover.sh proceeds
    # to the deblibs fallback instead of blocking forever.
    r = _run_apt(tmp_path, "_apt_get 1 update -qq",
                 {"APT_STUB_SLEEP": "10"})
    assert r.returncode == 124


def test_apt_get_propagates_failure(tmp_path):
    r = _run_apt(tmp_path, "_apt_get 90 install -y xvfb",
                 {"APT_STUB_EXIT": "100"})
    assert r.returncode == 100


def test_recover_apt_steps_are_bounded_and_nonfatal():
    text = SCRIPT.read_text()
    assert 'URIST_APT_UPDATE_TIMEOUT_S:-90' in text
    assert 'URIST_APT_INSTALL_TIMEOUT_S:-180' in text
    # Exactly one sudo apt-get invocation, inside _apt_get
    # under timeout(1) — no bare unbounded call anywhere.
    code = [l for l in text.splitlines()
            if not l.strip().startswith("#")]
    assert sum("sudo apt-get" in l for l in code) == 1
    assert 'timeout --kill-after=10s "${bound}s"' in text
    assert "continuing with cached libs" in text
