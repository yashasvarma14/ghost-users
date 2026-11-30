"""
Build the side-by-side demo used on the Overview page.

Picks one persona's session on Variant A and one on Variant B, copies their screenshots into
assets/demo/ as small JPEGs, and writes assets/demo/demo.json with the step-by-step script
(thought, action, frustration, which planted flaw the step ran into).

Why a copy instead of reading runs/ directly: runs/ is gitignored and can be cleaned up,
but the demo on the front page should always work, even on a fresh clone.

    python scripts/build_demo.py                                  # defaults below
    python scripts/build_demo.py --a <run_id> --b <run_id>
"""

import argparse
import json
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from ghost import config  # noqa: E402
from ghost.analysis import flaw_hint  # noqa: E402

# Margaret (68, low tech, high patience) on the photo version of the store, from a live race.
# On B she runs into F1 (hidden cart), F2 (Continue vs Proceed) and F4 (popup) in order,
# then still finishes, which tells the whole story in one session.
DEFAULT_A = "20261129-102724-825_margaret_A"
DEFAULT_B = "20261129-102724-825_margaret_B"
OUT = ROOT / "assets" / "demo"

def export(run_id: str, tag: str) -> dict:
    run = json.loads((config.RUNS_DIR / run_id / "run.json").read_text(encoding="utf-8"))
    steps, seen_cart = [], False
    for s in run["steps"]:
        seen_cart = seen_cart or s.get("page") == "cart"
        src = config.RUNS_DIR / s["screenshot"]
        name = f"{tag}_{s['step']:02d}.jpg"
        img = Image.open(src).convert("RGB")
        img.thumbnail((960, 960))           # half-size is plenty for a framed preview
        img.save(OUT / name, "JPEG", quality=82, optimize=True)
        steps.append({
            "step": s["step"], "page": s.get("page"), "url": s["url"],
            "thought": s["thought"].replace("�", "·"),
            "action": s["action"], "target": s.get("target_label"),
            "frustration": s["frustration"], "flaw": flaw_hint(s, tag, seen_cart),
            "img": name,
        })
    return {"run_id": run_id, "variant": tag, "status": run["status"], "steps": steps}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", default=DEFAULT_A)
    ap.add_argument("--b", default=DEFAULT_B)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    a, b = export(args.a, "A"), export(args.b, "B")
    persona = json.loads((config.RUNS_DIR / args.b / "run.json").read_text(encoding="utf-8"))["persona"]
    demo = {"persona": {k: persona[k] for k in ("id", "name", "age", "description", "device", "tech_comfort", "patience")},
            "A": a, "B": b}
    (OUT / "demo.json").write_text(json.dumps(demo, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Wrote {len(a['steps'])} + {len(b['steps'])} steps to {OUT}")


if __name__ == "__main__":
    main()
