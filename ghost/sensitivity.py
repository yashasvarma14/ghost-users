"""
Sensitivity analysis: do the results depend on the frustration rules we picked?

Frustration is computed from the obstacles the ghosts reported (see ghost/agent.py), and every session
logged its obstacle step by step. So we can replay each recorded session under a different rulebook,
with no new API calls, and see whether "B is worse than A" still holds.

Replaying a session under rules R:
  - walk its logged steps, recomputing frustration with R;
  - if R would have made the ghost rage-quit earlier, the session ends there as a failure;
  - if the ghost originally rage-quit but R would NOT have made it quit, we don't know what it would have
    done next ("censored"), so results are reported as a pessimistic and an optimistic bound;
  - otherwise the logged outcome stands (verified from the placed order, as everywhere else).
Sanity check built in: replaying with today's rules must reproduce the logged outcomes exactly.

    python -m ghost.sensitivity                       # headline experiment
    python -m ghost.sensitivity exp-20261129-085419-redesign-v3
"""

import itertools
import json
import sys

from scipy import stats

from ghost import config
from ghost import analysis

CONFUSION = {"unclear_label", "couldnt_find"}
RAGE_AFTER = {"low": 1, "medium": 2, "high": None}   # quit structure stays: impatient quit sooner

# Today's rules (ghost/agent.py), so the grid includes the setting actually used.
BASELINE = {"bump_low": 2, "bump_other": 1, "lowtech_extra": 1, "quit_at": 5, "cooldown": 2}
GRID = {
    "bump_low": [1, 2, 3],        # frustration added per obstacle, low-patience personas
    "bump_other": [1, 2],         # ... everyone else
    "lowtech_extra": [0, 1],      # extra for low tech comfort on confusing labels / not finding things
    "quit_at": [4, 5],            # frustration level that counts as "fed up"
    "cooldown": [2, 3],           # calm steps in a row needed to drop frustration by 1
}


def replay(run: dict, R: dict) -> dict:
    p = run["persona"]
    patience, low_tech = p.get("patience"), p.get("tech_comfort") == "low"
    limit = RAGE_AFTER.get(patience)
    bump = R["bump_low"] if patience == "low" else R["bump_other"]
    f, smooth, consec, levels = 1, 0, 0, []

    def hit(obstacle, failed):
        nonlocal f, smooth
        if obstacle not in (None, "none") or failed:
            f = min(5, f + bump + (R["lowtech_extra"] if low_tech and obstacle in CONFUSION else 0))
            smooth = 0
        else:
            smooth += 1
            if smooth >= R["cooldown"]:
                f, smooth = max(1, f - 1), 0

    for s in run["steps"]:
        obstacle = s.get("obstacle")
        hit(obstacle, False)
        levels.append(f)
        stuck = obstacle not in (None, "none")
        consec = consec + 1 if (f >= R["quit_at"] and stuck) else 0
        own_end = s["action"] in ("finish", "give_up") and not s.get("forced_by_trait")
        if limit and consec >= limit and not own_end:
            return {"outcome": "fail", "censored": False, "levels": levels, "quit_step": s["step"]}
        if s.get("forced_by_trait"):  # it quit here originally, but these rules wouldn't have made it
            return {"outcome": None, "censored": True, "levels": levels, "quit_step": None}
        if not s["ok"] and s["action"] not in ("finish", "give_up"):
            hit("error", True)
    return {"outcome": "success" if analysis.verified_success(run) else "fail", "censored": False,
            "levels": levels, "quit_step": None}


def run_grid(exp_id: str) -> dict:
    manifest, runs = analysis.load_experiment(exp_id)
    runs = [r for r in runs if r.get("variant") in ("A", "B")]
    logged = {r["run_id"]: bool(analysis.verified_success(r)) for r in runs}

    # sanity check: today's rules must reproduce every logged outcome
    base = {r["run_id"]: replay(r, BASELINE) for r in runs}
    mismatches = [rid for rid, res in base.items() if res["censored"] or (res["outcome"] == "success") != logged[rid]]

    settings = []
    keys = list(GRID)
    for combo in itertools.product(*GRID.values()):
        R = dict(zip(keys, combo))
        row = dict(R, baseline=(R == BASELINE))
        for v in ("A", "B"):
            res = [replay(r, R) for r in runs if r["variant"] == v]
            n = len(res)
            wins = sum(x["outcome"] == "success" for x in res)
            cens = sum(x["censored"] for x in res)
            lv = [l for x in res for l in x["levels"]]
            row.update({f"n_{v}": n, f"succ_lo_{v}": wins / n, f"succ_hi_{v}": (wins + cens) / n,
                        f"censored_{v}": cens, f"frust_{v}": sum(lv) / len(lv) if lv else 0})
            row[f"wins_lo_{v}"], row[f"wins_hi_{v}"] = wins, wins + cens
        # the gap, using the bound least favorable to our claim (A pessimistic, B optimistic)
        row["gap_conservative"] = row["succ_lo_A"] - row["succ_hi_B"]
        row["gap_central"] = (row["succ_lo_A"] + row["succ_hi_A"]) / 2 - (row["succ_lo_B"] + row["succ_hi_B"]) / 2
        _, row["fisher_p_conservative"] = stats.fisher_exact(
            [[row["wins_lo_A"], row["n_A"] - row["wins_lo_A"]], [row["wins_hi_B"], row["n_B"] - row["wins_hi_B"]]])
        settings.append(row)

    n = len(settings)
    summary = {
        "experiment_id": exp_id, "settings": n, "sanity_mismatches": mismatches,
        "b_worse_conservative": sum(s["gap_conservative"] > 0 for s in settings),
        "significant_conservative": int(sum(s["fisher_p_conservative"] < 0.05 for s in settings)),
        "frust_b_higher": sum(s["frust_B"] > s["frust_A"] for s in settings),
        "gap_min": min(s["gap_conservative"] for s in settings),
        "gap_max": max(s["gap_central"] for s in settings),
        "baseline": next(s for s in settings if s["baseline"]),
    }
    out = {"summary": summary, "settings": settings, "grid": GRID, "baseline": BASELINE}
    (config.RUNS_DIR / "experiments" / f"{exp_id}_sensitivity.json").write_text(json.dumps(out, indent=2, default=float), encoding="utf-8")
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    exp = sys.argv[1] if len(sys.argv) > 1 else "exp-20261129-183057-current-store"
    s = run_grid(exp)["summary"]
    b = s["baseline"]
    print(f"{exp}: {s['settings']} rule settings tested")
    print(f"  sanity check (today's rules reproduce the logs): {'OK' if not s['sanity_mismatches'] else s['sanity_mismatches']}")
    print(f"  B worse than A (conservative bound): {s['b_worse_conservative']}/{s['settings']}")
    print(f"  significant at 0.05 (Fisher, conservative): {s['significant_conservative']}/{s['settings']}")
    print(f"  B more frustrating than A: {s['frust_b_higher']}/{s['settings']}")
    print(f"  success gap A-B: {100*s['gap_min']:.0f} to {100*s['gap_max']:.0f} pts")
    print(f"  today's rules: A {100*b['succ_lo_A']:.0f}%  B {100*b['succ_lo_B']:.0f}%  p={b['fisher_p_conservative']:.3f}")
