"""Deterministic offline subprocess fixture; NEVER use for live account checks."""
import json
from pathlib import Path
import sys
import time


CONTEXT = "1" * 64  # synthetic identity, not a credential


def status(**overrides):
    print(json.dumps({
        "version": 1, "status": "ready", "authenticated": True,
        "allowance_only": True, "billing_disabled": True, "context": CONTEXT,
        "warnings": [],
    } | overrides))


def turn(response, **overrides):
    print(json.dumps({
        "version": 1, "status": "completed", "response": response,
        "context": CONTEXT, "warnings": [],
    } | overrides))


mode = sys.argv[1]
if mode == "status":
    status()
elif mode == "status-unknown":
    status(status="unknown")
elif mode == "status-exhausted":
    status(status="quota_exhausted")
elif mode == "status-unauthenticated":
    status(authenticated=False)
elif mode == "status-billed":
    status(billing_disabled=False)
elif mode == "status-nonboolean":
    status(allowance_only=1)
elif mode == "status-warning":
    status(warnings=["SYNTHETIC_SECRET_STATUS"])
elif mode in ("status-flip", "status-context-flip"):
    marker = Path(sys.argv[2])
    if marker.exists():
        if mode == "status-flip":
            status(status="quota_exhausted")
        else:
            status(context="2" * 64)
    else:
        marker.write_text("synthetic", encoding="utf-8")
        status()
elif mode == "solver":
    turn("Synthetic proposal: measure precision.")
elif mode == "critic":
    prompt = sys.argv[2] if len(sys.argv) == 3 else sys.stdin.read()
    if "Synthetic proposal" not in prompt:
        raise SystemExit(7)
    turn("Synthetic critique: also measure recall.")
elif mode == "moderator":
    if "Synthetic critique" not in sys.stdin.read():
        raise SystemExit(8)
    turn("Synthetic conclusion: measure precision and recall; no execution authorized.")
elif mode == "fail":
    print("SYNTHETIC_SECRET_NONZERO")
    raise SystemExit(9)
elif mode == "large":
    print("x" * 120000)
elif mode == "large-response":
    turn("x" * 17000)
elif mode == "slow":
    time.sleep(5)
elif mode == "empty":
    pass
elif mode == "warning-stderr":
    print("SYNTHETIC_SECRET_STDERR", file=sys.stderr)
    turn("SYNTHETIC_SECRET_RESPONSE")
elif mode == "raw-warning":
    print("SYNTHETIC_SECRET_WARNING")
elif mode == "warning-envelope":
    turn("SYNTHETIC_SECRET_RESPONSE", warnings=["SYNTHETIC_SECRET_WARNING"])
elif mode == "wrong-context":
    turn("SYNTHETIC_SECRET_RESPONSE", context="3" * 64)
elif mode == "bad-json":
    print('{"version":1,"version":1}')
else:
    raise SystemExit(10)
