"""
Run ONE ghost on ONE site and print each step as it happens.

    python scripts/run_one.py --persona margaret --variant A
    python scripts/run_one.py --persona jordan --variant B --headed      # watch the browser
    python scripts/run_one.py --persona alex --url https://example.com --goal "Find the contact page"
    python scripts/run_one.py --persona alex --variant A --mock          # no API key needed (plumbing test)
"""


import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run from anywhere: make the repo root importable

import argparse
import json
import sys

# Windows terminals default to cp1252, which can't print emoji. Force UTF-8.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from ghost import config
from ghost.agent import run_ghost
from ghost.brain import ClaudeBrain, MockBrain
from scripts.serve_site import ensure_servers_running

FRUSTRATION_COLORS = {1: "🟢", 2: "🟢", 3: "🟡", 4: "🟠", 5: "🔴"}


def load_personas():
    return {p["id"]: p for p in json.loads(config.PERSONAS_FILE.read_text(encoding="utf-8"))}


def print_step(entry, record):
    label = entry["target_label"]
    target = "" if label is None else (f' "{label}"' if label else " (unlabeled element)")
    args = {k: v for k, v in entry["args"].items() if k != "element_id"}
    mark = "" if entry["ok"] else f"  ✗ {entry['result']}"
    print(f"  {entry['step']:>2}. {FRUSTRATION_COLORS.get(entry['frustration'], '⚪')} "
          f"[{entry['page'] or '?'}] {entry['action']}{target} {args if args else ''}{mark}")
    print(f"      💭 \"{entry['thought']}\"")


def main():
    personas = load_personas()
    gt = json.loads(config.GROUND_TRUTH_FILE.read_text(encoding="utf-8"))
    ap = argparse.ArgumentParser()
    ap.add_argument("--persona", default="alex", choices=list(personas))
    ap.add_argument("--variant", choices=["A", "B"], help="CampusEats variant (starts the local server)")
    ap.add_argument("--url", help="any other start URL instead of a CampusEats variant")
    ap.add_argument("--goal", default=gt["goal"])
    ap.add_argument("--headed", action="store_true", help="show the browser window")
    ap.add_argument("--mock", action="store_true", help="use the rule-based mock brain (no API calls)")
    args = ap.parse_args()

    if args.url:
        url = args.url
    else:
        variant = args.variant or "A"
        url = ensure_servers_running()[variant]
        args.variant = variant

    persona = personas[args.persona]
    brain = MockBrain if args.mock else ClaudeBrain
    print(f"{persona['emoji']} {persona['name']} ({persona['age']}, {persona['device']}, "
          f"tech {persona['tech_comfort']}, patience {persona['patience']})")
    print(f"Goal: {args.goal}\nStart: {url}\nModel: {'mock' if args.mock else config.MODEL}\n")

    rec = run_ghost(persona, args.goal, url, variant=args.variant, brain_cls=brain,
                    on_step=print_step, headless=not args.headed)

    print(f"\nResult: {rec['status'].upper()} - {rec['end_reason']}")
    print(f"Steps: {rec['num_steps']} | Time: {rec['duration_s']}s | Final page: {rec['final_page']} | "
          f"Avg frustration: {rec['avg_frustration']} | Cost: ${rec['cost_usd']:.3f}")
    print(f"Funnel path: {' → '.join(rec['pages_visited'])}")
    if rec["site_order"]:
        print(f"Order placed: {rec['site_order']['number']}, total ${rec['site_order']['totals']['total']:.2f}")
    print(f"Saved: runs/{rec['run_id']}/run.json")


if __name__ == "__main__":
    main()
