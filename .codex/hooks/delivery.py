"""Advisory Codex hooks for the delivery project."""

import json
from pathlib import Path
import subprocess
import sys


def main():
    event = json.load(sys.stdin)
    event_name = event.get("hook_event_name")
    if event_name == "SessionStart":
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": (
                    "Delivery project workflows: use $delivery-performance-analysis "
                    "for KPI reporting and delay diagnosis, and $delivery-risk-modeling "
                    "for placement-time prediction and evaluation."
                ),
            }
        }))
    elif event_name == "Stop":
        root = Path(__file__).resolve().parents[2]
        for options in ([], ["--cached"]):
            check = subprocess.run(
                ["git", "diff", "--check", *options],
                cwd=root, capture_output=True, check=False,
            )
            if check.returncode:
                print(json.dumps({
                    "systemMessage": (
                        "Git diff check reported an issue. Run git diff --check "
                        "and git diff --cached --check to inspect it."
                    )
                }))
                return



if __name__ == "__main__":
    main()
