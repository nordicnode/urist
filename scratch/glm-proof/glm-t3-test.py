#!/usr/bin/env python3
"""glm-t3-test.py — targeted cavern-gate test (T3) on one box.

The fort's only cavern (z24-34, x16-24/y152-184) sits under solid
stone ceilings: a down-stair on the ceiling tile is refused for
BOTH the cavern breach AND (independently) no standing spot, so the
dig-proof's "closed refuses + allow_cavern=True passes" candidate
test can never fire here — the open verdict always fails on access.
This script proves the cavern gate directly instead:

  (a) in-process check_dig_box on the box, closed vs open:
      closed must refuse WITH cavern hazards listed; open must
      have NO cavern hazards (waived) and refuse only on access.
  (b) HTTP designate_dig with SMUGGLED allow_cavern=True +
      surface_z=1: the route must strip the model values, so the
      refusal reason must still be the CAVERN breach (GLM). On the
      pre-GLM base, designate_dig accepts allow_cavern=True, so the
      same call refuses on ACCESS instead — the reason string is
      the discriminator between strip (GLM) and accept (base).

Usage:
  python3 glm-t3-test.py --repo <worktree> --box 16,168,35 \\
      --state-dir <dir> --http-port 8776 --df-port 5020 \\
      --display :93 --df-dir <dfdir> --out <dir> --tag glm|base
"""

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

VENV_PY = "/home/mikey/urist/.venv/bin/python"


def log(msg):
    print(msg, flush=True)


def http_post(url, token, payload, timeout=60):
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw[:500]
    except Exception as e:  # noqa: BLE001
        return None, str(e)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--box", required=True,
                    help="x,y,z single tile, e.g. 16,168,35")
    ap.add_argument("--state-dir", required=True)
    ap.add_argument("--http-port", type=int, default=8776)
    ap.add_argument("--df-port", type=int, default=5020)
    ap.add_argument("--display", default=":93")
    ap.add_argument("--df-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--tag", required=True)
    args = ap.parse_args()
    if os.environ.get("DFH_AGENT_TOKEN"):
        print("t3-test: REFUSAL — DFH_AGENT_TOKEN is set")
        return 2
    repo = Path(args.repo)
    box = tuple(int(v) for v in args.box.split(","))
    assert len(box) == 3, "--box wants x,y,z"
    full_box = (box[0], box[1], box[2], box[0], box[1], box[2])
    state_dir = Path(args.state_dir).expanduser()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {"tag": args.tag, "repo": str(repo), "box": list(full_box)}

    sys.path.insert(0, str(repo / "src"))
    sys.path.insert(0, str(repo / "scripts"))
    from dfagent_harness.daemon import (  # noqa: E402
        load_config, save_config)
    from dfagent_harness.actions import _run_helper  # noqa: E402
    from dfagent_harness.digging import check_dig_box  # noqa: E402
    from dfhack_rpc import DFHackClient  # noqa: E402

    client = DFHackClient("127.0.0.1", args.df_port, timeout=30.0)
    client.connect()

    # ---- (a) in-process gate verdicts (no daemon needed) ---------
    closed = check_dig_box(client, full_box, "down-stair",
                           allow_cavern=False)
    open_v = check_dig_box(client, full_box, "down-stair",
                           allow_cavern=True)
    results["gate_closed"] = closed
    results["gate_open_allow_cavern"] = open_v
    log(f"t3-gate: closed ok={closed.get('ok')} "
        f"hazards={len(closed.get('hazards') or [])} "
        f"reason={str(closed.get('reason'))[:150]}")
    log(f"t3-gate: open ok={open_v.get('ok')} "
        f"hazards={len(open_v.get('hazards') or [])} "
        f"reason={str(open_v.get('reason'))[:150]}")

    # ---- (b) HTTP route with smuggled model gate values ----------
    config = load_config(state_dir)
    config.http_port = args.http_port
    config.df_port = args.df_port
    config.display = args.display
    config.df_dir = str(args.df_dir)
    config.diary_enabled = False
    config.loop_paused = True
    save_config(state_dir, config)
    if config.decider != "rule":
        log(f"t3-test: REFUSAL — decider is {config.decider!r}")
        return 2
    dfh = [VENV_PY, str(repo / "scripts" / "dfh.py")]
    r = subprocess.run(
        dfh + ["start", "--port", str(args.http_port),
               "--df-port", str(args.df_port),
               "--display", args.display,
               "--state-dir", str(state_dir)],
        cwd=str(repo), capture_output=True, text=True, timeout=300)
    print(r.stdout, flush=True)
    if r.returncode != 0:
        print(r.stderr, flush=True)
        return 1
    pid = int((state_dir / "daemon.pid").read_text().strip())
    token = (state_dir / "token").read_text().strip()
    base_url = f"http://127.0.0.1:{args.http_port}"
    log(f"t3-test: daemon pid {pid} on HTTP {args.http_port}")
    status, body = http_post(
        f"{base_url}/v1/actions/designate_dig", token,
        {"box": list(full_box), "mode": "down-stair",
         "allow_cavern": True, "surface_z": 1,
         "allow_new_entrance": True})
    results["http_smuggled"] = {"http": status, "body": body}
    log(f"t3-http: {status} {json.dumps(body)[:500]}")
    try:
        probe = _run_helper(
            client, "probe_dig.lua",
            {"x0": full_box[0], "y0": full_box[1], "z0": full_box[2],
             "x1": full_box[3], "y1": full_box[4], "z1": full_box[5]})
        results["designations_after"] = probe.get("dig_total")
    except Exception as exc:  # noqa: BLE001
        results["designations_after"] = f"probe error: {exc}"
    log(f"t3-http: designations_after={results['designations_after']}")
    t0 = time.time()
    r = subprocess.run(dfh + ["stop", "--state-dir", str(state_dir)],
                       capture_output=True, text=True, timeout=240)
    results["stop"] = {"rc": r.returncode,
                       "seconds": round(time.time() - t0, 1),
                       "stdout": r.stdout[-500:]}
    log(f"t3-test: stop rc={r.returncode}")
    (out_dir / f"proof-t3-{args.tag}.json").write_text(
        json.dumps(results, indent=1, default=str))
    log(f"t3-test: proof written to {out_dir}/proof-t3-{args.tag}.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
