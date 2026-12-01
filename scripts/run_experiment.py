"""
Run many ghosts: every chosen persona x every variant x N repetitions.

    python scripts/run_experiment.py                         # all 5 personas, A and B, N=3 (30 runs)
    python scripts/run_experiment.py --n 1 --variants A      # quick smoke run
    python scripts/run_experiment.py --personas jordan dave --n 2
    python scripts/run_experiment.py --parallel 3            # 3 browsers at once (faster, flakier)
    python scripts/run_experiment.py --yes                   # skip the "are you sure?" prompt

Sequential is the default on purpose: it keeps API rate limits and Playwright
flakiness out of the results, and the cost is the same either way.

Every experiment writes runs/experiments/<experiment_id>.json with the PLAN
(how many runs each arm was supposed to get) and the run IDs it actually
produced. Stage 4 uses the plan for the sample-ratio check.
"""


import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run from anywhere: make the repo root importable

import argparse
import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from ghost import config
from ghost.agent import make_run_id, run_ghost
from ghost.brain import ClaudeBrain, MockBrain
from scripts.serve_site import ensure_servers_running

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Used for the estimate until we have real past runs to average.
DEFAULT_COST_PER_RUN = 0.08
DEFAULT_SECONDS_PER_RUN = 40


def load_personas():
    return {p["id"]: p for p in json.loads(config.PERSONAS_FILE.read_text(encoding="utf-8"))}


def past_run_averages():
    """Average cost and duration of real (non-mock) runs already on disk.
    Better than a made-up number once I've done a few runs."""
    costs, times = [], []
    for f in config.RUNS_DIR.glob("*/run.json"):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if r.get("model") != "mock" and r.get("num_steps"):
            costs.append(r["cost_usd"])
            times.append(r["duration_s"])
    if len(costs) >= 2:
        return sum(costs) / len(costs), sum(times) / len(times), len(costs)
    return DEFAULT_COST_PER_RUN, DEFAULT_SECONDS_PER_RUN, 0


def print_estimate(n_runs, parallel, mock):
    cost, secs, based_on = past_run_averages()
    if mock:
        cost = 0.0
    wall = n_runs * (secs + 4) / max(parallel, 1)  # +4s browser startup per run
    source = f"average of {based_on} past runs" if based_on else "rough default guess"
    print(f"Estimate: {n_runs} runs × ~${cost:.3f} = ~${n_runs * cost:.2f} in API costs, "
          f"~{wall / 60:.1f} min wall-clock ({source}).")


def build_plan(personas, variants, n):
    plan = [(p, v, i) for p in personas for v in variants for i in range(n)]
    # Interleave A and B (instead of all A then all B) so that if the API gets
    # slow or something breaks halfway, it hurts both arms equally.
    random.Random(42).shuffle(plan)
    return plan


def run_plan(persona_ids, variants, n, goal, mock=False, parallel=1, name="", on_done=None, on_crash=None,
             urls=None):
    """Runs the whole experiment and returns its manifest.

    Shared by the CLI below and the dashboard's A/B tab. `on_done(i, total, record)`
    and `on_crash(i, total, job, error)` are progress callbacks. `urls` = {"A": url, "B": url} compares
    any two sites instead of the bundled CampusEats store (no local servers are started then).
    """
    personas_all = load_personas()
    plan = build_plan(persona_ids, variants, n)
    custom = bool(urls)
    urls = urls or ensure_servers_running()
    exp_id = datetime.now().strftime("exp-%Y%m%d-%H%M%S") + (f"-{name}" if name else "")
    manifest = {
        "experiment_id": exp_id,
        "name": name,
        "goal": goal,
        "model": "mock" if mock else config.MODEL,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "personas": persona_ids,
        "variants": variants,
        "urls": {v: urls[v] for v in variants} if custom else None,
        "n_per_cell": n,
        # The plan, per arm. This is what the sample-ratio check compares against.
        "planned_runs": {v: len(persona_ids) * n for v in variants},
        "runs": [],
        "errors": [],
    }
    exp_file = config.RUNS_DIR / "experiments" / f"{exp_id}.json"
    exp_file.parent.mkdir(parents=True, exist_ok=True)

    def save():
        exp_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    def one(job):
        pid, variant, _ = job
        return run_ghost(personas_all[pid], goal, urls[variant], variant=variant,
                         brain_cls=MockBrain if mock else ClaudeBrain,
                         run_id=make_run_id(pid, variant), experiment_id=exp_id)

    def done(i, rec):
        manifest["runs"].append({k: rec[k] for k in
                                 ("run_id", "variant", "status", "num_steps", "duration_s", "cost_usd")}
                                | {"persona": rec["persona"]["id"]})
        save()
        if on_done:
            on_done(i, len(plan), rec)

    def crashed(i, job, e):  # one broken run shouldn't kill a 30-run experiment
        manifest["errors"].append({"job": list(job), "error": repr(e)})
        save()
        if on_crash:
            on_crash(i, len(plan), job, e)

    save()
    i = 0
    if parallel <= 1:
        for job in plan:
            i += 1
            try:
                done(i, one(job))
            except Exception as e:
                crashed(i, job, e)
    else:
        with ThreadPoolExecutor(max_workers=parallel) as pool:
            futures = {pool.submit(one, job): job for job in plan}
            for fut in as_completed(futures):
                i += 1
                try:
                    done(i, fut.result())
                except Exception as e:
                    crashed(i, futures[fut], e)
    manifest["finished_at"] = datetime.now().isoformat(timespec="seconds")
    save()
    return manifest


def main():
    personas_all = load_personas()
    gt = json.loads(config.GROUND_TRUTH_FILE.read_text(encoding="utf-8"))
    ap = argparse.ArgumentParser()
    ap.add_argument("--personas", nargs="+", default=["all"], help="persona ids, or 'all'")
    ap.add_argument("--variants", nargs="+", default=["A", "B"], choices=["A", "B"])
    ap.add_argument("--n", type=int, default=3, help="runs per persona per variant")
    ap.add_argument("--parallel", type=int, default=1, help="browsers at once (default 1 = sequential)")
    ap.add_argument("--goal", default=None, help="the task for every ghost (default: the CampusEats burrito order)")
    ap.add_argument("--url-a", help="compare your own sites: version A's start URL")
    ap.add_argument("--url-b", help="version B's start URL (use with --url-a and --goal)")
    ap.add_argument("--mock", action="store_true", help="rule-based brain, no API calls")
    ap.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    ap.add_argument("--name", default="", help="optional label for this experiment")
    ap.add_argument("--analyze", action="store_true", help="run analyze.py on the results when done")
    args = ap.parse_args()

    urls = None
    if args.url_a or args.url_b:
        if not (args.url_a and args.url_b and args.goal):
            sys.exit("Comparing your own sites needs --url-a, --url-b and --goal.")
        urls = {"A": args.url_a, "B": args.url_b}
    args.goal = args.goal or gt["goal"]

    persona_ids = list(personas_all) if args.personas == ["all"] else args.personas
    unknown = [p for p in persona_ids if p not in personas_all]
    if unknown:
        sys.exit(f"Unknown persona(s): {unknown}. Options: {list(personas_all)}")

    n_runs = len(persona_ids) * len(args.variants) * args.n
    print(f"Experiment: {len(persona_ids)} personas × {len(args.variants)} variants × N={args.n} "
          f"= {n_runs} runs, {'sequential' if args.parallel <= 1 else f'{args.parallel} in parallel'}"
          f"{' (MOCK brain)' if args.mock else f' (model {config.MODEL})'}")
    print_estimate(n_runs, args.parallel, args.mock)
    if not args.yes and input("Go? [y/N] ").strip().lower() != "y":
        sys.exit("Cancelled.")

    def on_done(i, total, rec):
        p = rec["persona"]
        print(f"[{i:>3}/{total}] {p['emoji']} {p['name']:<9} {rec['variant']}  "
              f"{rec['status']:<9} steps={rec['num_steps']:<2} {rec['duration_s']:>5.1f}s "
              f"${rec['cost_usd']:.3f}  path={'→'.join(rec['pages_visited'])}")

    def on_crash(i, total, job, e):
        print(f"[{i:>3}/{total}] {job[0]} {job[1]} CRASHED: {e!r}")

    t0 = time.time()
    manifest = run_plan(persona_ids, args.variants, args.n, args.goal, mock=args.mock,
                        parallel=args.parallel, name=args.name, on_done=on_done, on_crash=on_crash, urls=urls)
    total_cost = sum(r["cost_usd"] for r in manifest["runs"])
    print(f"\nDone: {len(manifest['runs'])} runs, {len(manifest['errors'])} crashes, "
          f"{(time.time() - t0) / 60:.1f} min, ${total_cost:.2f}.")
    for v in args.variants:
        arm = [r for r in manifest["runs"] if r["variant"] == v]
        wins = sum(r["status"] == "success" for r in arm)
        print(f"  Variant {v}: {wins}/{len(arm)} reported success (planned {manifest['planned_runs'][v]})")
    print(f"Saved: {config.RUNS_DIR / 'experiments' / (manifest['experiment_id'] + '.json')}")

    if args.analyze:
        from scripts import analyze
        m, rep, _ = analyze.run_analysis(manifest["experiment_id"], use_llm=not args.mock)
        analyze.print_report(m, rep)


if __name__ == "__main__":
    main()
