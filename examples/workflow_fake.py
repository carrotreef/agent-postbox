"""Offline deterministic adapter fixture. Not a live provider or account check."""
import json
import sys


CONTEXT = "a" * 64
PROPOSAL = {
    "version": 1,
    "conclusion": "Use precision and recall; keep the synthetic test separate from training.",
    "tasks": [
        {"key": "precision", "recipient": "solver",
         "description": "Calculate precision for the fixed synthetic matrix.",
         "acceptance": "Return precision for TP=3 and FP=1."},
        {"key": "recall", "recipient": "critic",
         "description": "Calculate recall for the fixed synthetic matrix.",
         "acceptance": "Return recall for TP=3 and FN=2."},
    ],
}


def turn(text):
    print(json.dumps({"version": 1, "status": "completed", "response": text,
                      "context": CONTEXT, "warnings": []}))


def main():
    mode = sys.argv[1]
    if mode in ("status", "status-unknown"):
        print(json.dumps({"version": 1, "status": "ready" if mode == "status" else "unknown",
                          "authenticated": True, "allowance_only": True,
                          "billing_disabled": True, "context": CONTEXT, "warnings": []}))
        return
    prompt = sys.stdin.read()
    if mode == "solver":
        if "Workflow round 1/2" in prompt:
            turn("Proposal A: compute precision from TP=3 and FP=1.")
        elif "Workflow round 2/2" in prompt and "Critique A" in prompt:
            turn("Revision B: accept recall and preserve a separate synthetic test.")
        elif "React to synchronized terminal task statuses" in prompt and "BUG: recall denominator omitted FN" in prompt:
            turn("Reaction: critic reported the denominator bug; add FN regression case after human approval.")
        else:
            raise SystemExit(3)
    elif mode == "critic":
        if "Workflow round 1/2" in prompt and "Proposal A" in prompt:
            turn("Critique A: precision misses false negatives; add recall.")
        elif "Workflow round 2/2" in prompt and "Revision B" in prompt:
            turn("Critique B: compute recall from TP=3 and FN=2; report both.")
        elif "React to synchronized terminal task statuses" in prompt and "BUG: recall denominator omitted FN" in prompt:
            turn("Reaction: acknowledge unresolved recall bug; propose denominator check, do not auto-run repair.")
        else:
            raise SystemExit(4)
    elif mode in ("moderator", "unknown-recipient", "bad-json", "duplicate-recipient"):
        if not all(marker in prompt for marker in ("Proposal A", "Critique A", "Revision B", "Critique B")):
            raise SystemExit(5)
        if mode == "bad-json":
            turn("This is not a structured proposal.")
        else:
            proposal = json.loads(json.dumps(PROPOSAL))
            if mode == "unknown-recipient":
                proposal["tasks"][1]["recipient"] = "outside"
            elif mode == "duplicate-recipient":
                proposal["tasks"][1]["recipient"] = "solver"
            turn(json.dumps(proposal))
    else:
        raise SystemExit(6)


if __name__ == "__main__":
    main()
