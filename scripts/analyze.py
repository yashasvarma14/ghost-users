"""
Analyze an experiment and print the results.

    python scripts/analyze.py                      # latest experiment
    python scripts/analyze.py --experiment exp-20261129-034500-main
    python scripts/analyze.py --no-llm             # stats only, skip the issue-extraction calls
    python scripts/analyze.py --refresh            # redo the LLM issue extraction even if cached

Writes runs/experiments/<experiment_id>_report.json (the dashboard reads this).
"""


import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run from anywhere: make the repo root importable

import argparse
import json
import sys

from ghost import config
from ghost import analysis

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def pct(x):
    return f"{100 * x:.0f}%"


def fmt_p(p):
    return "< 0.0001" if p < 0.0001 else f"= {p:.4f}"


def report_path(exp_id):
    return config.RUNS_DIR / "experiments" / f"{exp_id}_report.json"


def run_analysis(exp_id="latest", use_llm=True, refresh=False):
    manifest, runs = analysis.load_experiment(exp_id)
    path = report_path(manifest["experiment_id"])
    cached = None if refresh or not path.exists() else json.loads(path.read_text(encoding="utf-8"))
    report = analysis.build_report(manifest, runs, use_llm=use_llm, cached=cached)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=float), encoding="utf-8")
    return manifest, report, path


def print_report(manifest, rep):
    print(f"\n=== {manifest['experiment_id']} ===")
    print(f"Goal: {rep['goal']}")
    print(f"{rep['n_runs']} runs | model {manifest['model']} | ghost cost ${rep['total_cost_usd']:.2f}")

    print("\n-- Persona breakdown --")
    for p in rep["persona_breakdown"]:
        print(f"  {p['persona']:<12} {p['variant']}  success {pct(p['success_rate']):>4}  "
              f"steps {p['avg_steps']:>4}  frustration {p['avg_frustration']:.2f}  gave up {p['gave_up']}/{p['runs']}")

    if rep.get("urls"):
        print("\nSites: " + "   ".join(f"{v} = {u}" for v, u in rep["urls"].items()))
        print("Success is what each ghost reported (orders can only be verified on CampusEats).")
    if rep["funnel"]:
        print("\n-- Funnel (% of runs reaching each page) --")
    for v, stages in rep["funnel"].items():
        print(f"  {v}: " + "  →  ".join(f"{s['stage']} {s['pct']:.0f}%" for s in stages))

    if "ab" in rep:
        ab = rep["ab"]
        a, b = ab["per_arm"]["A"], ab["per_arm"]["B"]
        t = ab["success_test"]
        print("\n-- A/B experiment --")
        la, lb = ("A", "B") if rep.get("urls") else ("A (clean)", "B (flawed)")
        print(f"  {'':<22}{la:>12}{lb:>12}")
        print(f"  {'runs':<22}{a['n']:>12}{b['n']:>12}")
        print(f"  {'success rate':<22}{pct(a['success_rate']):>12}{pct(b['success_rate']):>12}")
        print(f"  {'avg steps (all)':<22}{a['avg_steps']:>12.1f}{b['avg_steps']:>12.1f}")
        fs = lambda x: f"{x:.1f}" if x is not None else "-"
        print(f"  {'avg steps (successes)':<22}{fs(a['avg_steps_success']):>12}{fs(b['avg_steps_success']):>12}")
        print(f"  {'avg frustration':<22}{a['avg_frustration']:>12.2f}{b['avg_frustration']:>12.2f}")
        print(f"  {'avg time (s)':<22}{a['avg_duration_s']:>12.1f}{b['avg_duration_s']:>12.1f}")
        print(f"  {'gave up':<22}{a['gave_up']:>12}{b['gave_up']:>12}")
        print(f"  {'claimed ≠ verified':<22}{a['claim_mismatches']:>12}{b['claim_mismatches']:>12}")
        print(f"\n  Success rate difference (A − B): {100 * t['diff']:+.1f} pts, "
              f"95% CI [{100 * t['ci_low']:+.1f}, {100 * t['ci_high']:+.1f}]")
        print(f"  Two-proportion z-test: z = {t['z']:.2f}, p {fmt_p(t['p_value'])} "
              f"→ {'significant' if t['significant'] else 'not significant'} at α = {t['alpha']}")
        print(f"  Fisher's exact test: p {fmt_p(t['fisher_p'])}")
        if t["small_sample_warning"]:
            print("  ⚠ Small cell counts: trust Fisher's p over the z-test, and treat the CI as approximate.")
        for name, key in (("Steps, successful runs", "steps_test"), ("Avg frustration", "frustration_test")):
            w = ab[key]
            if w["p_value"] is not None:
                print(f"  {name} (Welch t-test): A {w['mean_a']:.2f} vs B {w['mean_b']:.2f}, p {fmt_p(w['p_value'])}")
        s = ab["srm"]
        print(f"  Sample ratio check: planned {s['planned']}, got {s['observed']}"
              + (f", χ² p = {s['p_value']:.3f}" if s.get("p_value") is not None else "")
              + f" → {'OK' if s['ok'] else 'PROBLEM'}. {s['message']}")

    print("\n-- Usability score (0-100) --")
    for v, u in rep["usability"].items():
        print(f"  {v}: {u['score']}  (success {u['success_component']}, calm {u['calm_component']}, "
              f"efficiency {u['efficiency_component']})")

    if "llm" in rep:
        for v, issues in rep["llm"]["issues"].items():
            print(f"\n-- Issues the ghosts surfaced on {v} ({len(issues)}) --")
            for i, iss in enumerate(issues):
                print(f"  {i + 1}. [{iss['severity']}] {iss['title']} ({iss['page']}, {len(iss['run_ids'])} runs)")
                if iss["quotes"]:
                    print(f"       “{iss['quotes'][0]}”")
    if "flaw_detection" in rep:
        fd = rep["flaw_detection"]
        print(f"\n-- Flaw detection vs ground truth: {pct(fd['detection_rate'])} "
              f"({len(fd['detected'])}/{len(fd['per_flaw'])} planted flaws found) --")
        for f in fd["per_flaw"]:
            print(f"  {'✓' if f['detected'] else '✗'} {f['id']} {f['name']}: "
                  f"surfaced in {pct(f['run_coverage'])} of B runs")
        if fd["unplanned_issues"]:
            print(f"  Other issues on B not in ground truth: {fd['unplanned_issues']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--experiment", default="latest")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    manifest, rep, path = run_analysis(args.experiment, use_llm=not args.no_llm, refresh=args.refresh)
    print_report(manifest, rep)
    print(f"\nSaved: {path}")


if __name__ == "__main__":
    main()
