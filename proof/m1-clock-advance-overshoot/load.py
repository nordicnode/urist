"""Put the scratch fort under M1-like load (dig designations +
manager orders, as the M1 tick-1 actions did) so the re-measurement
can see whether the tick rate -- and the advance overshoot -- moves
when dwarves are actively working. Scratch daemon 8788 only.
"""
import json
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8788"
TOKEN = Path("/tmp/m1-clock-state/token").read_text().strip()


def post(path, body):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(), method="POST",
        headers={"content-type": "application/json",
                 "authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode())


print(post("/v1/actions/designate_dig",
           {"box": [85, 85, 64, 95, 95, 64], "mode": "dig"}))
print(post("/v1/actions/manager_order_create",
           {"job_type": "PrepareMeal", "amount": 8}))
print("LOAD-OK")
