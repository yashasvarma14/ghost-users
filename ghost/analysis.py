"""
Turning a pile of run.json files into findings.

Everything here works on a plain list of run dicts, so the same code powers
the CLI (scripts/analyze.py) and the Streamlit dashboard. The only parts that call the
LLM are extract_issues() and match_flaws(), and their output gets cached in
the report file so I don't pay for them twice.

Sections:
  1. Loading runs
  2. Per-run metrics (incl. "verified" success, not just what the ghost claims)
  3. Funnel
  4. A/B statistics (z-test, CI, Fisher, Welch, sample-ratio check)
  5. Usability score
  6. LLM friction detection + matching against ground_truth.json
"""

import json
import math
from collections import defaultdict

import anthropic
import numpy as np
from scipy import stats

from ghost import config

# ---------------------------------------------------------------------------
# 1. Loading
# ---------------------------------------------------------------------------


def load_ground_truth() -> dict:
    return json.loads(config.GROUND_TRUTH_FILE.read_text(encoding="utf-8"))


def list_experiments() -> list[dict]:
    """All experiment manifests, newest first."""
    out = []
    for f in sorted((config.RUNS_DIR / "experiments").glob("exp-*.json"), reverse=True):
        if f.name.endswith(("_report.json", "_sensitivity.json")):
            continue  # derived files that live next to the manifests
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        if "experiment_id" in m:  # only real experiment manifests
            out.append(m)
    return out


def load_experiment(exp_id: str = "latest") -> tuple[dict, list[dict]]:
    exps = list_experiments()
    if not exps:
        raise FileNotFoundError("No experiments in runs/experiments yet. Run scripts/run_experiment.py first.")
    manifest = exps[0] if exp_id == "latest" else next(e for e in exps if e["experiment_id"] == exp_id)
    runs = [load_run(r["run_id"]) for r in manifest["runs"]]
    return manifest, [r for r in runs if r]


def load_run(run_id: str) -> dict | None:
    f = config.RUNS_DIR / run_id / "run.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


def load_all_runs(include_mock: bool = False) -> list[dict]:
    runs = []
    for f in sorted(config.RUNS_DIR.glob("*/run.json"), reverse=True):
        r = json.loads(f.read_text(encoding="utf-8"))
        if include_mock or r.get("model") != "mock":
            runs.append(r)
    return runs


# ---------------------------------------------------------------------------
# 2. Per-run metrics
# ---------------------------------------------------------------------------


def verified_success(run: dict) -> bool | None:
    """Did the order ACTUALLY meet the goal? (CampusEats only.)

    The ghost saying "done!" isn't proof. On CampusEats the placed order sits in
    localStorage, so I can check it against the goal: reached confirmation, one
    burrito (the Burrito Bowl doesn't count), total under $15.
    Returns None for sites where we can't check (then I fall back to the ghost's word).
    """
    gt = load_ground_truth()["success_criteria"]
    order = run.get("site_order")
    if run.get("final_page") is None and order is None:
        return None  # not a CampusEats run
    if run.get("final_page") != gt["final_page"] or not order:
        return False
    burritos = sum(l["qty"] for l in order["lines"] if l["id"] == gt["required_item"])
    return burritos == gt["required_qty"] and order["totals"]["total"] < gt["max_total_usd"]


def run_summary(run: dict) -> dict:
    """One flat row per run - this is the table everything else is built on."""
    v = verified_success(run)
    claimed = run.get("status") == "success"
    steps = run.get("steps", [])
    return {
        "run_id": run["run_id"],
        "persona_id": run["persona"]["id"],
        "persona": run["persona"]["name"],
        "emoji": run["persona"].get("emoji", "👤"),
        "device": run["persona"].get("device"),
        "variant": run.get("variant") or "-",
        "status": run.get("status"),
        "claimed_success": claimed,
        "success": v if v is not None else claimed,
        # The ghost said it succeeded but the order says otherwise (or vice versa).
        "claim_mismatch": v is not None and v != claimed,
        "steps": run.get("num_steps", len(steps)),
        "duration_s": run.get("duration_s"),
        "final_page": run.get("final_page") or "?",
        "avg_frustration": run.get("avg_frustration"),
        "max_frustration": run.get("max_frustration"),
        "gave_up": run.get("status") == "gave_up",
        "rage_quit": any(s.get("forced_by_trait") for s in steps),
        "end_reason": run.get("end_reason", ""),
        "cost_usd": run.get("cost_usd", 0),
        "order_total": (run.get("site_order") or {}).get("totals", {}).get("total"),
    }


def frustration_timeline(runs: list[dict]) -> list[dict]:
    """Long-format rows (one per step) for the frustration line chart."""
    rows = []
    for r in runs:
        for s in r.get("steps", []):
            rows.append({"run_id": r["run_id"], "persona": r["persona"]["name"],
                         "variant": r.get("variant") or "-", "step": s["step"],
                         "frustration": s["frustration"], "page": s.get("page"),
                         "thought": s["thought"], "action": s["action"]})
    return rows


# ---------------------------------------------------------------------------
# 3. Funnel
# ---------------------------------------------------------------------------


def funnel(runs: list[dict], stages: list[str] | None = None) -> dict:
    """% of runs that reached each stage, per variant.

    A run "reached" stage k if it ever landed on stage k or any later stage
    (so a funnel can only go down, which is how funnels are read).
    """
    stages = stages or load_ground_truth()["funnel_stages"]
    out = {}
    by_variant = defaultdict(list)
    for r in runs:
        by_variant[r.get("variant") or "-"].append(r)
    for variant, vruns in sorted(by_variant.items()):
        counts = [0] * len(stages)
        for r in vruns:
            seen = [stages.index(p) for p in r.get("pages_visited", []) + [r.get("final_page")] if p in stages]
            deepest = max(seen) if seen else -1
            for i in range(deepest + 1):
                counts[i] += 1
        n = len(vruns)
        out[variant] = [{"stage": s, "runs": c, "pct": round(100 * c / n, 1) if n else 0.0}
                        for s, c in zip(stages, counts)]
    return out


# ---------------------------------------------------------------------------
# 4. A/B statistics
# ---------------------------------------------------------------------------


def two_proportion_test(x_a: int, n_a: int, x_b: int, n_b: int, alpha: float = 0.05) -> dict:
    """Classic two-proportion z-test (pooled SE) + Wald CI on the difference (unpooled SE).

    Difference is reported as A - B, so positive = the clean variant does better.
    With N=15 per arm the normal approximation is shaky, so I also report
    Fisher's exact test, which is valid at any sample size.
    """
    p_a, p_b = x_a / n_a, x_b / n_b
    diff = p_a - p_b
    pooled = (x_a + x_b) / (n_a + n_b)
    se_pooled = math.sqrt(pooled * (1 - pooled) * (1 / n_a + 1 / n_b))
    if se_pooled == 0:  # both arms 0% or both 100% -> no evidence of a difference
        z, p_value = 0.0, 1.0
    else:
        z = diff / se_pooled
        p_value = 2 * (1 - stats.norm.cdf(abs(z)))
    se_unpooled = math.sqrt(p_a * (1 - p_a) / n_a + p_b * (1 - p_b) / n_b)
    zcrit = stats.norm.ppf(1 - alpha / 2)
    _, fisher_p = stats.fisher_exact([[x_a, n_a - x_a], [x_b, n_b - x_b]])
    small_sample = min(x_a, n_a - x_a, x_b, n_b - x_b) < 5
    return {
        "p_a": p_a, "p_b": p_b, "diff": diff, "z": z, "p_value": p_value,
        "ci_low": diff - zcrit * se_unpooled, "ci_high": diff + zcrit * se_unpooled,
        "fisher_p": fisher_p, "significant": p_value < alpha, "alpha": alpha,
        "small_sample_warning": small_sample,
    }


def welch(a: list[float], b: list[float]) -> dict:
    """Welch's t-test for continuous metrics (steps, frustration, time)."""
    a, b = [x for x in a if x is not None], [x for x in b if x is not None]
    if len(a) < 2 or len(b) < 2 or (np.var(a) == 0 and np.var(b) == 0):
        return {"mean_a": np.mean(a) if a else None, "mean_b": np.mean(b) if b else None,
                "t": None, "p_value": None}
    import warnings
    with warnings.catch_warnings():  # one arm all-identical (e.g. frustration 1.0) is fine, just noisy
        warnings.simplefilter("ignore", RuntimeWarning)
        t, p = stats.ttest_ind(a, b, equal_var=False)
    return {"mean_a": float(np.mean(a)), "mean_b": float(np.mean(b)), "t": float(t), "p_value": float(p)}


def sample_ratio_check(planned: dict, observed: dict, alpha: float = 0.01) -> dict:
    """Sample ratio mismatch (SRM) check.

    If I planned 15 runs per arm but B only got 12 (crashes, timeouts...), the
    comparison may be biased - e.g. maybe B crashes exactly when it's most
    confusing. Chi-square goodness-of-fit of observed counts vs the planned split.
    alpha = 0.01 is the usual SRM threshold in industry A/B tooling.
    """
    arms = sorted(planned)
    obs = np.array([observed.get(a, 0) for a in arms], dtype=float)
    plan = np.array([planned[a] for a in arms], dtype=float)
    if obs.sum() == 0:
        return {"ok": False, "p_value": None, "planned": planned, "observed": observed,
                "message": "no runs observed"}
    expected = plan / plan.sum() * obs.sum()
    chi2, p = stats.chisquare(obs, expected)
    complete = all(observed.get(a, 0) == planned[a] for a in arms)
    ok = p >= alpha
    msg = ("Both arms got exactly the planned number of runs." if complete else
           "Some runs are missing, but the A:B ratio is still consistent with the plan." if ok else
           "SAMPLE RATIO MISMATCH: one arm lost disproportionately many runs. Treat results with caution.")
    return {"ok": ok, "complete": complete, "chi2": float(chi2), "p_value": float(p),
            "planned": planned, "observed": observed, "message": msg}


def ab_results(rows: list[dict], planned: dict | None = None) -> dict:
    arms = {v: [r for r in rows if r["variant"] == v] for v in ("A", "B")}
    if not arms["A"] or not arms["B"]:
        return {"error": "need runs on both A and B"}
    per_arm = {}
    for v, rs in arms.items():
        per_arm[v] = {
            "n": len(rs),
            "successes": sum(r["success"] for r in rs),
            "success_rate": sum(r["success"] for r in rs) / len(rs),
            "avg_steps": float(np.mean([r["steps"] for r in rs])),
            # Quitters end early and drag "avg steps" DOWN, which hides friction.
            # Steps among successful runs is the fair efficiency comparison.
            "avg_steps_success": (float(np.mean([r["steps"] for r in rs if r["success"]]))
                                  if any(r["success"] for r in rs) else None),
            "avg_frustration": float(np.mean([r["avg_frustration"] for r in rs if r["avg_frustration"] is not None])),
            "avg_duration_s": float(np.mean([r["duration_s"] for r in rs])),
            "gave_up": sum(r["gave_up"] for r in rs),
            "claim_mismatches": sum(r["claim_mismatch"] for r in rs),
        }
    a, b = per_arm["A"], per_arm["B"]
    observed = {v: per_arm[v]["n"] for v in arms}
    return {
        "per_arm": per_arm,
        "success_test": two_proportion_test(a["successes"], a["n"], b["successes"], b["n"]),
        "steps_test": welch([r["steps"] for r in arms["A"] if r["success"]],
                            [r["steps"] for r in arms["B"] if r["success"]]),
        "frustration_test": welch([r["avg_frustration"] for r in arms["A"]], [r["avg_frustration"] for r in arms["B"]]),
        "srm": sample_ratio_check(planned or observed, observed),
    }


def persona_breakdown(rows: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for r in rows:
        groups[(r["persona"], r["emoji"], r["variant"])].append(r)
    out = []
    for (name, emoji, variant), rs in sorted(groups.items()):
        out.append({"persona": f"{emoji} {name}", "variant": variant, "runs": len(rs),
                    "success_rate": round(sum(r["success"] for r in rs) / len(rs), 2),
                    "avg_steps": round(float(np.mean([r["steps"] for r in rs])), 1),
                    "avg_frustration": round(float(np.mean([r["avg_frustration"] or 1 for r in rs])), 2),
                    "gave_up": sum(r["gave_up"] for r in rs)})
    return out


# ---------------------------------------------------------------------------
# 5. Usability score
# ---------------------------------------------------------------------------


def usability_score(rows: list[dict], ideal_steps: float | None = None) -> dict:
    """One 0-100 number for the slide. Deliberately simple and transparent:

        50% task success rate
      + 30% calmness      (1 - (avg frustration - 1) / 4)   -> frustration 1 = 100%, 5 = 0%
      + 20% efficiency    (ideal steps / avg steps of successful runs, capped at 1)

    ideal_steps defaults to the fewest steps any successful run took, i.e. the
    best path a ghost actually found.
    """
    if not rows:
        return {"score": None}
    success_rate = sum(r["success"] for r in rows) / len(rows)
    avg_f = float(np.mean([r["avg_frustration"] or 1 for r in rows]))
    calm = 1 - (avg_f - 1) / 4
    ok_steps = [r["steps"] for r in rows if r["success"]]
    if ideal_steps is None:
        ideal_steps = min(ok_steps) if ok_steps else None
    eff = min(1.0, ideal_steps / float(np.mean(ok_steps))) if ok_steps and ideal_steps else 0.0
    score = 100 * (0.5 * success_rate + 0.3 * calm + 0.2 * eff)
    return {"score": round(score, 1), "success_component": round(success_rate, 3),
            "calm_component": round(calm, 3), "efficiency_component": round(eff, 3), "ideal_steps": ideal_steps}


# ---------------------------------------------------------------------------
# 6. Friction detection (LLM)
# ---------------------------------------------------------------------------

ISSUES_SCHEMA = {
    "type": "object",
    "properties": {
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "page": {"type": "string"},
                    "severity": {"type": "string", "enum": ["low", "medium", "high"]},
                    "run_ids": {"type": "array", "items": {"type": "string"}},
                    "quotes": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "description", "page", "severity", "run_ids", "quotes"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["issues"],
    "additionalProperties": False,
}

MATCH_SCHEMA = {
    "type": "object",
    "properties": {
        "matches": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "issue_index": {"type": "integer"},
                    "flaw_id": {"type": "string", "description": "A planted flaw id, or NONE"},
                    "rationale": {"type": "string"},
                },
                "required": ["issue_index", "flaw_id", "rationale"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["matches"],
    "additionalProperties": False,
}


def _llm_json(prompt: str, schema: dict) -> tuple[dict, dict]:
    client = anthropic.Anthropic(max_retries=3)
    resp = client.messages.create(
        model=config.MODEL,
        max_tokens=16000,
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
        messages=[{"role": "user", "content": prompt}],
    )
    if resp.stop_reason == "refusal":
        raise RuntimeError("model declined the analysis request")
    text = next(b.text for b in resp.content if b.type == "text")
    usage = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
    return json.loads(text), usage


def _thought_log(runs: list[dict]) -> str:
    lines = []
    for r in runs:
        p = r["persona"]
        lines.append(f"\n## run {r['run_id']} | {p['name']} ({p['age']}, {p['device']}, tech {p['tech_comfort']}, "
                     f"patience {p['patience']}) | outcome: {r['status']} - {r.get('end_reason', '')}")
        for s in r.get("steps", []):
            fail = "" if s["ok"] else f" [FAILED: {s['result']}]"
            lines.append(f"- step {s['step']} on {s.get('page') or s['url']}: {s['action']} "
                         f"{s.get('target_label') or ''}{fail} | obstacle={s.get('obstacle')} "
                         f"| frustration={s['frustration']} | \"{s['thought']}\"")
    return "\n".join(lines)


def extract_issues(runs: list[dict]) -> tuple[list[dict], dict]:
    """Summarize all the ghosts' thoughts into a de-duplicated list of usability issues.

    IMPORTANT: this step never sees ground_truth.json. If it did, it could just
    "find" the planted flaws and the detection rate would be meaningless.
    """
    prompt = f"""You are a UX researcher. Below are think-aloud logs from usability test sessions where
simulated users tried to complete this goal: "{runs[0]['goal']}".

Identify the distinct usability issues these sessions reveal. Merge duplicates across sessions.
For each issue give: a short title, a one-sentence description, the page it happens on, severity
(high = blocks or nearly blocks the goal, medium = causes confusion/delay, low = minor annoyance),
the run_ids where it shows up, and 1-3 short verbatim quotes from the thoughts as evidence.
Only report issues supported by the logs. Don't invent issues, and don't list things that went fine.
Order issues from most to least important.

LOGS
{_thought_log(runs)}"""
    data, usage = _llm_json(prompt, ISSUES_SCHEMA)
    return data["issues"], usage


def match_flaws(issues: list[dict], flaws: list[dict]) -> tuple[list[dict], dict]:
    """Second, separate LLM call: map each discovered issue to a planted flaw (or NONE)."""
    if not issues:
        return [], {"input_tokens": 0, "output_tokens": 0}
    issue_txt = "\n".join(f"{i}. {x['title']}: {x['description']} (page: {x['page']})" for i, x in enumerate(issues))
    flaw_txt = "\n".join(f"{f['id']}. {f['name']}: {f['description']}" for f in flaws)
    prompt = f"""Match each discovered usability issue to the planted flaw it describes, if any.
An issue matches a flaw only if it is clearly about the same underlying problem (same element/mechanism),
not just the same page. Use flaw_id "NONE" if it matches no planted flaw. Return one entry per issue.

DISCOVERED ISSUES
{issue_txt}

PLANTED FLAWS
{flaw_txt}"""
    data, usage = _llm_json(prompt, MATCH_SCHEMA)
    return data["matches"], usage


def flaw_detection(runs_b: list[dict], issues: list[dict], matches: list[dict], flaws: list[dict]) -> dict:
    """Detection rate = planted flaws found by at least one issue / planted flaws.
    Also: for each flaw, the share of B runs whose thoughts surfaced it (recall per session)."""
    b_ids = {r["run_id"] for r in runs_b}
    by_flaw = {f["id"]: {"flaw": f, "issues": [], "runs": set()} for f in flaws}
    unplanned = []
    for m in matches:
        if not 0 <= m["issue_index"] < len(issues):
            continue
        issue = issues[m["issue_index"]]
        if m["flaw_id"] in by_flaw:
            by_flaw[m["flaw_id"]]["issues"].append(issue["title"])
            by_flaw[m["flaw_id"]]["runs"] |= set(issue["run_ids"]) & b_ids
        else:
            unplanned.append(issue["title"])
    detected = [fid for fid, d in by_flaw.items() if d["issues"]]
    return {
        "detection_rate": len(detected) / len(flaws) if flaws else None,
        "detected": detected,
        "missed": [fid for fid in by_flaw if fid not in detected],
        "per_flaw": [{"id": fid, "name": d["flaw"]["name"], "detected": bool(d["issues"]),
                      "matched_issues": d["issues"],
                      "run_coverage": round(len(d["runs"]) / len(b_ids), 2) if b_ids else 0}
                     for fid, d in by_flaw.items()],
        "unplanned_issues": unplanned,
    }


# ---------------------------------------------------------------------------
# Putting it together
# ---------------------------------------------------------------------------


def build_report(manifest: dict | None, runs: list[dict], use_llm: bool = True, cached: dict | None = None) -> dict:
    gt = load_ground_truth()
    # Two sites of your own: no known funnel pages and no planted flaws to score against.
    custom = bool(manifest and manifest.get("urls"))
    rows = [run_summary(r) for r in runs]
    variants = sorted({r["variant"] for r in rows})
    report = {
        "experiment_id": manifest["experiment_id"] if manifest else None,
        "goal": runs[0]["goal"] if runs else None,
        "n_runs": len(runs),
        "rows": rows,
        "urls": manifest.get("urls") if manifest else None,
        "funnel": {} if custom else funnel(runs, gt["funnel_stages"]),
        "persona_breakdown": persona_breakdown(rows),
        # Same yardstick for every variant: the shortest successful path found on ANY variant.
        "usability": {v: usability_score([r for r in rows if r["variant"] == v],
                                         ideal_steps=min((r["steps"] for r in rows if r["success"]), default=None))
                      for v in variants},
        "total_cost_usd": round(sum(r["cost_usd"] or 0 for r in rows), 3),
    }
    if "A" in variants and "B" in variants:
        report["ab"] = ab_results(rows, manifest.get("planned_runs") if manifest else None)

    # LLM part: reuse the cache if it's for exactly the same runs.
    run_ids = sorted(r["run_id"] for r in runs)
    if cached and cached.get("llm", {}).get("run_ids") == run_ids:
        report["llm"] = cached["llm"]
    elif use_llm and runs:
        llm = {"run_ids": run_ids, "issues": {}, "usage": {"input_tokens": 0, "output_tokens": 0}}
        for v in variants:
            vr = [r for r in runs if (r.get("variant") or "-") == v]
            issues, u = extract_issues(vr)
            llm["issues"][v] = issues
            for k in u:
                llm["usage"][k] += u[k]
        if "B" in llm["issues"] and not custom:
            matches, u = match_flaws(llm["issues"]["B"], gt["flaws"])
            llm["matches_B"] = matches
            for k in u:
                llm["usage"][k] += u[k]
        report["llm"] = llm
    if "llm" in report and "matches_B" in report["llm"]:
        runs_b = [r for r in runs if r.get("variant") == "B"]
        report["flaw_detection"] = flaw_detection(runs_b, report["llm"]["issues"]["B"],
                                                  report["llm"]["matches_B"], gt["flaws"])
    return report


def flaw_hint(step: dict, variant: str | None, seen_cart: bool = False) -> str | None:
    """Best guess at which planted CampusEats flaw a single step ran into, for live callouts.

    Uses the page the ghost was on, the obstacle it reported, and whether it has reached the cart
    yet (stuck on the menu *before* finding the cart is F1; bounced back to the menu *from* the
    cart by "Continue" is F2). It's a display hint only; the real flaw detection rate comes from
    the blind LLM issue extraction (match_flaws).
    """
    if variant != "B":
        return None
    obs, page = step.get("obstacle"), step.get("page")
    if obs in (None, "none"):
        return None
    if page == "item":
        return "F1"
    if page == "menu":
        return "F2" if seen_cart else "F1"
    if page == "cart":
        return "F2"
    if page == "checkout":
        return {"blocked": "F4", "error": "F3"}.get(obs)
    return None
