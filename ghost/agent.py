"""
The core loop: observe -> decide -> act -> log, until the ghost finishes,
gives up, or hits a guardrail.

Guardrails (from the brief):
  - max steps per run (15 by default, fewer for impatient personas)
  - wall-clock timeout per run (60s by default)
  - the browser physically can't navigate off the starting host:port
  - anything that looks like a real card number gets swapped for the 4242 test card

Output: runs/<run_id>/run.json plus one screenshot per step in the same folder.
`on_step` is a callback so the Streamlit dashboard can show steps live.
"""

import json
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import Error as PWError
from playwright.sync_api import TimeoutError as PWTimeout
from playwright.sync_api import sync_playwright

from ghost import config
from ghost.brain import ClaudeBrain
from ghost.observer import format_elements, observe

# Patience isn't just a prompt line - it also changes the rules of the run.
# Impatient people get fewer steps and quit the moment they're fed up.
# Calibration: the clean path on Variant A takes ~8 steps and the shortest
# possible path through flawed Variant B takes ~10 (finding the hidden cart,
# closing the popup...). So even the least patient ghost CAN finish B if it
# doesn't get confused. Failing has to come from the UX, not from my budget.
PATIENCE_STEP_BUDGET = {"low": 12, "medium": 14, "high": 15}
# How many max-frustration (5) steps in a row before we force a quit.
# None = never forced, the persona can push through.
PATIENCE_RAGE_QUIT_AFTER = {"low": 1, "medium": 2, "high": None}

# --- The frustration model -------------------------------------------------
# My first live runs showed that if I just ask Claude "how frustrated are you,
# 1-5?", it stays politely around 2-3 no matter what: nobody ever hit 5, so the
# patience rules never fired. So the work is split:
#   - Claude (the perceiver) reports WHAT went wrong each step: `obstacle`.
#   - This code (the persona model) turns obstacles into a frustration score
#     using the traits. That makes trait effects explicit and explainable.
# The model's own 1-5 self-rating is still logged as `frustration_self`.
OBSTACLE_PENALTY = {"low": 2, "medium": 1, "high": 1}        # by patience
CONFUSION_OBSTACLES = {"unclear_label", "couldnt_find"}       # low tech comfort feels these extra


def update_frustration(current: int, obstacle: str, action_failed: bool, smooth_streak: int,
                       persona: dict) -> tuple[int, int]:
    """Returns (new frustration, new smooth-step streak)."""
    hit = obstacle not in ("none", None) or action_failed
    if hit:
        bump = OBSTACLE_PENALTY.get(persona.get("patience"), 1)
        if persona.get("tech_comfort") == "low" and obstacle in CONFUSION_OBSTACLES:
            bump += 1  # guessing is stressful when you're not confident with tech
        return min(5, current + bump), 0
    smooth_streak += 1
    if smooth_streak >= 2:  # two calm steps in a row -> cool down a little
        return max(1, current - 1), 0
    return current, smooth_streak


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _safe_text(text: str) -> tuple[str, str | None]:
    """Never let anything that looks like a real card number get typed."""
    digits = re.sub(r"[\s-]", "", text)
    if digits.isdigit() and 13 <= len(digits) <= 19 and not digits.startswith("4242"):
        return config.FAKE_DATA["card"], "replaced a card-like number with the 4242 test card"
    return text, None


def _locate(page, element_id):
    loc = page.locator(f'[data-ghost-id="{element_id}"]')
    if loc.count() == 0:
        raise LookupError
    return loc.first


def _type_into(page, element_id, text) -> str:
    text, note = _safe_text(text or "")
    _locate(page, element_id).fill(text, timeout=config.ACTION_TIMEOUT_MS)
    return f'typed "{text}"' + (f" ({note})" if note else "")


def _choose(page, element_id, wanted) -> tuple[bool, str]:
    el = _locate(page, element_id)
    try:
        el.select_option(label=wanted, timeout=config.ACTION_TIMEOUT_MS)
    except (PWTimeout, PWError):
        # Model said "Large" but the option text is "Large (+$2.50)" - match loosely.
        options = el.evaluate("s => Array.from(s.options).map(o => o.text)")
        match = next((o for o in options if wanted.lower() in o.lower()), None)
        if not match:
            return False, f'there is no option called "{wanted}"'
        el.select_option(label=match, timeout=config.ACTION_TIMEOUT_MS)
        wanted = match
    return True, f'selected "{wanted}"'


def _execute(page, action: str, args: dict) -> tuple[bool, str]:
    """Do the action in the browser. Returns (ok, human-readable result).

    Error messages are phrased as what a user would experience ("nothing
    happened") rather than Playwright jargon, because they go back into the
    ghost's history and it should react like a person would.
    """
    try:
        if action == "click":
            _locate(page, args.get("element_id")).click(timeout=config.ACTION_TIMEOUT_MS)
            return True, "clicked"
        if action == "type":
            return True, _type_into(page, args.get("element_id"), args.get("text"))
        if action == "select":
            return _choose(page, args.get("element_id"), args.get("option", ""))
        if action == "fill_form":
            # Several fields in one step. Each field is tried on its own so one
            # bad element number doesn't throw away the rest.
            results, all_ok = [], True
            for f in args.get("fields", []):
                try:
                    tag = _locate(page, f["element_id"]).evaluate("e => e.tagName")
                    if tag == "SELECT":
                        ok, msg = _choose(page, f["element_id"], f["text"])
                    else:
                        ok, msg = True, _type_into(page, f["element_id"], f["text"])
                except LookupError:
                    ok, msg = False, "element not on screen"
                except (PWTimeout, PWError):
                    ok, msg = False, "couldn't type there"
                all_ok &= ok
                results.append(f'[{f["element_id"]}] {msg}')
            return all_ok, "; ".join(results) or "no fields given"
        if action == "scroll":
            sign = -1 if args.get("direction") == "up" else 1
            # scrollBy works the same on desktop and mobile emulation (mouse.wheel doesn't always).
            page.evaluate(f"window.scrollBy(0, {sign} * window.innerHeight * 0.8)")
            return True, f"scrolled {args.get('direction')}"
        if action == "go_back":
            resp = page.go_back(timeout=5000)
            return (True, "went back") if resp is not None else (False, "there was no previous page")
        if action in ("finish", "give_up", "no_action"):
            return True, action
        return False, f"unknown action {action}"
    except LookupError:
        return False, "that element number isn't on the screen"
    except PWTimeout as e:
        if "intercepts pointer events" in str(e):
            return False, "tried to click it but nothing happened - something seems to be covering it"
        return False, "couldn't interact with it (nothing happened)"
    except PWError as e:
        if "ERR_ABORTED" in str(e) or "net::" in str(e):
            return False, "that link leads off this website, which is out of bounds for this test"
        return False, f"browser error: {str(e).splitlines()[0][:120]}"


def _new_context(p, browser, persona):
    if persona.get("device") == "mobile":
        return browser.new_context(**p.devices[config.MOBILE_DEVICE])
    return browser.new_context(viewport=config.DESKTOP_VIEWPORT)


def make_run_id(persona_id: str, variant: str | None) -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    return f"{stamp}_{persona_id}" + (f"_{variant}" if variant else "")


def run_ghost(persona: dict, goal: str, start_url: str, variant: str | None = None,
              brain_cls=ClaudeBrain, on_step=None, on_phase=None, headless: bool = True,
              run_id: str | None = None, experiment_id: str | None = None,
              runs_dir: Path | None = None) -> dict:
    # on_phase(phase, info) is an optional finer-grained hook for the live race view:
    # "look" (screenshot taken), "think" (waiting on Claude), "act" (decision made). It lets the
    # dashboard narrate what the ghost is doing *during* a step, not only after it.
    def phase(name, **info):
        if on_phase:
            try:
                on_phase(name, info)
            except Exception:
                pass  # a UI hiccup must never break a run
    run_id = run_id or make_run_id(persona["id"], variant)
    run_dir = (runs_dir or config.RUNS_DIR) / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    brain = brain_cls(persona, goal)
    step_budget = min(config.MAX_STEPS, PATIENCE_STEP_BUDGET.get(persona.get("patience"), config.MAX_STEPS))
    rage_limit = PATIENCE_RAGE_QUIT_AFTER.get(persona.get("patience"))
    start_host = urlparse(start_url).netloc

    record = {
        "run_id": run_id,
        "experiment_id": experiment_id,
        "persona": persona,
        "goal": goal,
        "start_url": start_url,
        "variant": variant,
        "model": brain.model,
        "step_budget": step_budget,
        "started_at": _now(),
        "steps": [],
        "pages_visited": [],
        "blocked_navigations": [],
    }
    history: list[str] = []
    status, end_reason, agent_success = "max_steps", f"used all {step_budget} steps", None
    t0 = time.time()

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=headless, executable_path=config.CHROMIUM_PATH,
                                        args=config.BROWSER_ARGS)
        except PWError as e:
            if headless:
                raise
            # A visible window can fail to open when the dashboard runs without desktop access
            # (e.g. started from a background service): "spawn UNKNOWN". The test itself doesn't
            # need a window, so fall back to a hidden browser and note it instead of failing.
            browser = p.chromium.launch(headless=True, executable_path=config.CHROMIUM_PATH,
                                        args=config.BROWSER_ARGS)
            record["notes"] = record.get("notes", []) + [
                "Couldn't open a visible browser window here, so this run used a hidden one. "
                f"({str(e).splitlines()[0]})"]
            phase("note", text=record["notes"][-1])
        context = _new_context(p, browser, persona)

        # Domain guardrail, enforced by the browser itself: any page navigation to
        # another host:port gets aborted before it loads.
        def guard(route, request):
            if request.is_navigation_request() and urlparse(request.url).netloc not in (start_host, ""):
                record["blocked_navigations"].append(request.url)
                return route.abort()
            return route.continue_()
        context.route("**/*", guard)

        page = context.new_page()
        try:
            page.goto(start_url, wait_until="domcontentloaded", timeout=15000)
        except PWError as e:
            status, end_reason = "error", f"could not load start page: {str(e).splitlines()[0]}"
            step_budget = 0

        consecutive_rage = 0
        frustration, smooth = 1, 0
        for step in range(1, step_budget + 1):
            if time.time() - t0 > config.RUN_TIMEOUT_S:
                status, end_reason = "timeout", f"hit the {config.RUN_TIMEOUT_S:.0f}s time limit"
                break

            # Give the page a beat to settle (animations, popups), like a person would.
            page.wait_for_timeout(600)
            shot = run_dir / f"step_{step:02d}.png"
            try:
                obs = observe(page, shot)
            except PWError:
                page.wait_for_timeout(800)  # mid-navigation; try once more
                obs = observe(page, shot)
            tag = obs.get("page_tag") or urlparse(obs["url"]).path
            phase("look", step=step, url=obs["url"], page=obs.get("page_tag"),
                  screenshot=f"{run_id}/{shot.name}", n_elements=len(obs["elements"]))
            if not record["pages_visited"] or record["pages_visited"][-1] != tag:
                record["pages_visited"].append(tag)

            phase("think", step=step, frustration=frustration)
            try:
                decision = brain.decide(step, step_budget, obs, format_elements(obs), history, frustration)
            except Exception as e:  # API down, bad key, etc. - log it, don't crash the batch
                status, end_reason = "error", f"LLM call failed: {type(e).__name__}: {e}"
                break

            action, args = decision["action"], decision["args"]
            target = next((el for el in obs["elements"] if el["id"] == args.get("element_id")), None)

            # 1) React to what they just SAW (the obstacle they reported), before acting.
            frustration, smooth = update_frustration(frustration, decision.get("obstacle"), False, smooth, persona)

            # 2) Trait enforcement: if an impatient persona is maxed out, they close
            #    the tab right here instead of doing the action they picked.
            #    Only counts while they're STILL stuck (an obstacle this step). Bug I found in
            #    the redesign re-run: frustration lingers at 5 for a step after the problem is
            #    solved, so ghosts were rage-quitting right after closing the popup, with their
            #    finger on "Place order". Real people don't quit the moment things start working.
            forced_quit = False
            still_stuck = decision.get("obstacle") not in (None, "none")
            consecutive_rage = consecutive_rage + 1 if (frustration >= 5 and still_stuck) else 0
            if rage_limit and consecutive_rage >= rage_limit and action not in ("finish", "give_up"):
                forced_quit = True
                planned = (f"{action} '{target['label']}'" if target and target["label"]
                           else f"{action} an unlabeled element" if target else action)
                action = "give_up"
                args = {"reason": f"rage quit: frustration hit 5 ({persona['patience']} patience), "
                                  f"instead of: {planned}"}

            # 3) Act.
            phase("act", step=step, action=action, target=target["label"] if target else None,
                  thought=decision["thought"], obstacle=decision.get("obstacle"), frustration=frustration)
            ok, result = _execute(page, action, args)
            if action in ("click", "go_back") and ok:
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=4000)
                except PWError:
                    pass

            # 4) An action that failed ("nothing happened") is a new obstacle on top.
            if not ok and action not in ("finish", "give_up"):
                frustration, smooth = update_frustration(frustration, "error", True, smooth, persona)
            entry = {
                "step": step,
                "timestamp": _now(),
                "elapsed_s": round(time.time() - t0, 1),
                "url": obs["url"],
                "page": obs.get("page_tag"),
                "action": action,
                "args": args,
                "target_label": target["label"] if target else None,
                "target_type": target["type"] if target else None,
                "ok": ok,
                "result": result,
                "thought": decision["thought"],
                "frustration": frustration,                     # trait-adjusted (used everywhere)
                "frustration_self": decision["frustration"],    # what the model said
                "obstacle": decision.get("obstacle"),
                # Stored relative to the runs/ folder so the JSON still works if the project moves.
                "screenshot": f"{run_id}/{shot.name}",
                "error": decision.get("error"),
                "forced_by_trait": forced_quit,
            }
            record["steps"].append(entry)
            if on_step:
                on_step(entry, record)

            what = f'{action} [{args.get("element_id")}] "{entry["target_label"]}"' if target else f"{action} {args or ''}".strip()
            history.append(f'Step {step} on "{obs["title"]}": {what} -> {"OK" if ok else "FAILED"}: {result}. '
                           f'You thought: "{decision["thought"]}" (frustration {frustration}/5)')

            if action == "finish":
                agent_success = bool(args.get("success"))
                status = "success" if agent_success else "failed"
                end_reason = args.get("reason", "")
                break
            if action == "give_up":
                status, end_reason = "gave_up", args.get("reason", "")
                break


        # Final snapshot of where they ended up (after the last action).
        page.wait_for_timeout(400)
        final_shot = run_dir / "final.png"
        try:
            page.screenshot(path=str(final_shot), scale="css")
            final_tag = page.evaluate("() => document.body ? (document.body.dataset.page || null) : null")
            # CampusEats stores the placed order in localStorage. On other sites this is just null.
            site_order = page.evaluate("() => { try { return JSON.parse(localStorage.getItem('ce_last_order')) } catch (e) { return null } }")
        except PWError:
            final_tag, site_order = None, None
        final_url = page.url
        browser.close()

    final_tag_or_path = final_tag or urlparse(final_url).path
    if not record["pages_visited"] or record["pages_visited"][-1] != final_tag_or_path:
        record["pages_visited"].append(final_tag_or_path)

    frustrations = [s["frustration"] for s in record["steps"]]
    record.update({
        "finished_at": _now(),
        "duration_s": round(time.time() - t0, 1),
        "status": status,
        "end_reason": end_reason,
        "agent_reported_success": agent_success,
        "final_url": final_url,
        "final_page": final_tag,
        "final_screenshot": f"{run_id}/{final_shot.name}",
        "site_order": site_order,
        "num_steps": len(record["steps"]),
        "avg_frustration": round(sum(frustrations) / len(frustrations), 2) if frustrations else None,
        "max_frustration": max(frustrations) if frustrations else None,
        "usage": brain.usage,
        "cost_usd": round(brain.cost_usd(), 4),
    })
    (run_dir / "run.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return record
