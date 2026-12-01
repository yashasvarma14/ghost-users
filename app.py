"""
Ghost Users - Streamlit dashboard.

    streamlit run app.py

Pages (left sidebar):
  Live run       - watch AI personas use a site, step by step (the demo moment)
  Report         - journeys, funnel, frustration, issues, usability score
  A/B experiment - run or load A vs B, stats, flaw detection vs ground truth
  Personas       - who the ghosts are and how their traits change behavior

Visual style: white paper, black ink, one ultraviolet accent for Variant B and flaws (ui/swiss.css).
Online mode: set GHOST_PASSCODE in the host's secrets to lock anything that spends API credit.
All the real logic lives in ghost/ and scripts/; this file is just UI.
"""

import base64
import hashlib
import hmac
import html
import json
import os
import queue
import re
import threading
import time

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from ghost import config
from ghost import analysis
from ghost.agent import run_ghost
from ghost.brain import ClaudeBrain
from scripts.run_experiment import past_run_averages, run_plan
from scripts.serve_site import ensure_servers_running, port_in_use

st.set_page_config(page_title="Ghost Users", page_icon=str(config.ROOT / "assets" / "icon.svg"), layout="wide",
                   initial_sidebar_state="expanded")

# ---------------------------------------------------------------------------
# Online mode (Streamlit Community Cloud)
# ---------------------------------------------------------------------------
# Locally nothing changes. When GHOST_PASSCODE is set (in the host's secrets), the app is "online":
# anyone can browse the saved results, but anything that calls the API needs the passcode, runs only
# against CampusEats, and counts toward a daily session cap. Without an API key at all, live runs are off.


def _secret(name: str) -> str | None:
    if os.getenv(name):
        return os.getenv(name)
    try:
        v = st.secrets.get(name)
    except Exception:  # no secrets file locally
        return None
    if v:
        os.environ[name] = str(v)  # the Anthropic client and config read the environment
    return str(v) if v else None


PASSCODE = _secret("GHOST_PASSCODE")
ONLINE = bool(PASSCODE)
_secret("ANTHROPIC_API_KEY")
DAILY_CAP = int(_secret("GHOST_DAILY_SESSION_CAP") or 40)  # sessions per day online (a race is 2)
USAGE_FILE = config.RUNS_DIR / ".online_usage.json"


def sessions_used_today() -> int:
    try:
        u = json.loads(USAGE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return 0
    return u.get("count", 0) if u.get("date") == time.strftime("%Y-%m-%d") else 0


def record_sessions(n: int) -> None:
    USAGE_FILE.parent.mkdir(parents=True, exist_ok=True)
    USAGE_FILE.write_text(json.dumps({"date": time.strftime("%Y-%m-%d"), "count": sessions_used_today() + n}),
                          encoding="utf-8")


def spend_gate(key: str, sessions: int = 0) -> bool:
    """True if this visitor may spend API credit right now. Otherwise renders why not (or the passcode box)."""
    if not os.getenv("ANTHROPIC_API_KEY"):
        st.info("Live runs are off in this copy because no API key is set. Everything else, including every "
                "recorded session, works without one.", icon=":material/lock:")
        return False
    if not ONLINE:
        return True
    if not st.session_state.get("unlocked"):
        st.markdown('<div class="mini">Live runs use real API calls, so they need a passcode here. '
                    'The recorded race on Overview and every session in Report work without one.</div>',
                    unsafe_allow_html=True)
        tries = st.session_state.get("pc_tries", 0)
        if tries >= 5:
            st.error("Too many wrong attempts. Reload the page to try again.")
            return False
        with st.form(f"pc_{key}", border=False):
            code = st.text_input("Passcode", type="password", label_visibility="collapsed", placeholder="Passcode")
            if st.form_submit_button("Unlock live runs", icon=":material/lock_open:"):
                if hmac.compare_digest(code.encode(), PASSCODE.encode()):
                    st.session_state.unlocked = True
                    st.rerun()
                st.session_state.pc_tries = tries + 1
                time.sleep(1.5)  # slows down guessing
                st.error("That passcode didn't work.")
        return False
    if sessions_used_today() + sessions > DAILY_CAP:
        st.warning(f"Today's limit of {DAILY_CAP} live sessions is used up. It resets tomorrow.",
                   icon=":material/hourglass_empty:")
        return False
    return True


@st.cache_resource
def browser_setup() -> dict:
    """Online (Linux) only: make sure Playwright has a Chromium to drive, once per server start.

    packages.txt installs Debian's chromium, which brings every system library a browser needs. Playwright's own
    build is downloaded on first use; if that fails, the agent falls back to the system binary."""
    state = {"ready": False, "note": ""}

    def work():
        import shutil, subprocess, sys
        from playwright.sync_api import sync_playwright

        def launches(path=None) -> bool:
            try:
                with sync_playwright() as p:
                    p.chromium.launch(headless=True, executable_path=path, args=config.BROWSER_ARGS).close()
                return True
            except Exception as e:
                state["note"] = str(e).splitlines()[0][:200]
                return False
        if not launches():
            subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], capture_output=True, timeout=600)
            if not launches():
                system = shutil.which("chromium") or shutil.which("chromium-browser")
                if system and launches(system):
                    config.CHROMIUM_PATH = system
                else:
                    return
        state["ready"] = True
    if ONLINE:
        threading.Thread(target=work, daemon=True).start()
    else:
        state["ready"] = True
    return state


if ONLINE and os.getenv("ANTHROPIC_API_KEY"):
    browser_setup()  # start preparing the browser in the background as soon as anyone visits

# ---------------------------------------------------------------------------
# Design tokens
# ---------------------------------------------------------------------------
# "Swiss lab": white paper, black ink, one signal violet (mirrors ui/swiss.css).
ACCENT = "#5b2bff"
TEXT, TEXT_2, MUTED = "#0a0a0a", "#3a3a3a", "#767676"
SURFACE, SURFACE_2, BORDER, HAIR = "#ffffff", "#f3f3f1", "#0a0a0a", "#d9d9d4"
# Data colors: A (control) is black, B (the flawed design) is signal violet, so violet
# always points at the problem. Black vs violet also separates cleanly for color-blind readers.
VARIANT_COLORS = {"A": "#0a0a0a", "B": "#5b2bff", "-": "#767676"}
# Status palette for frustration. Always shown with a number and a word, never color alone.
FRUSTRATION = {
    1: ("#0f8a3a", "Calm"), 2: ("#5aa35a", "Fine"), 3: ("#d99a00", "Annoyed"),
    4: ("#ec835a", "Frustrated"), 5: ("#d03b3b", "About to quit"),
}
STATUS = {  # status -> (material icon, label, color)
    "success": ("check_circle", "Completed", "#0ca30c"),
    "failed": ("cancel", "Failed", "#d03b3b"),
    "gave_up": ("logout", "Gave up", "#d03b3b"),
    "max_steps": ("hourglass_bottom", "Ran out of steps", "#fab219"),
    "timeout": ("timer_off", "Timed out", "#fab219"),
    "error": ("error", "Error", "#d03b3b"),
}
# One pictogram per persona, drawn with the variable "Material Symbols Outlined" font at a thin weight
# and at its native 20/24px grid so the strokes land on whole pixels (sharper than the old 21px icons).
PERSONA_ICON = {"jordan": "directions_run", "margaret": "elderly", "priya": "calculate", "dave": "stroller",
                "alex": "bolt"}
ACTION_ICON = {"click": "ads_click", "type": "keyboard", "fill_form": "edit_note", "select": "arrow_drop_down_circle",
               "scroll": "swap_vert", "go_back": "undo", "finish": "flag", "give_up": "logout", "no_action": "more_horiz"}

# All styling lives in ui/swiss.css (plain CSS with variables, easier to read than CSS inside an f-string).
st.markdown(f"<style>{(config.ROOT / 'ui' / 'swiss.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)


def ms(name: str, size: int | None = None, color: str | None = None) -> str:
    """Inline Material Symbols line icon (bundled with Streamlit)."""
    style = (f"font-size:{size}px;" if size else "") + (f"color:{color};" if color else "")
    return f'<span class="ms" style="{style}">{name}</span>'


@st.cache_resource
def site_urls():
    # Start the two local CampusEats servers once per Streamlit process.
    return ensure_servers_running()


@st.cache_data
def load_personas():
    return json.loads(config.PERSONAS_FILE.read_text(encoding="utf-8"))


URLS = site_urls()
PERSONAS = load_personas()
PERSONA_BY_ID = {p["id"]: p for p in PERSONAS}
GT = analysis.load_ground_truth()
st.session_state.setdefault("live_runs", [])


# ---------------------------------------------------------------------------
# Rendering helpers
# ---------------------------------------------------------------------------

def page_header(eyebrow: str, title: str, subtitle: str):
    # The eyebrow argument is kept so call sites don't change, but it isn't shown: an eyebrow over every
    # page title is one of the most common "generated" tells. The sidebar already says where you are.
    st.markdown(f'<div class="ph"><h1>{title}</h1><p>{subtitle}</p></div>',
                unsafe_allow_html=True)


def section(icon: str, title: str, hint: str = ""):
    # icon arg kept so call sites don't change, but titles are text-only (cleaner, less "clip-art").
    st.markdown(f'<div class="sec">{title}<span class="hint">{hint}</span></div>', unsafe_allow_html=True)


def metrics(items: list[tuple]):
    """items: (icon, label, value, sub, tone) with tone in {None, 'good', 'bad'}."""
    cards = "".join(
        f'<div class="metric"><div class="label">{l}</div><div class="value">{v}</div>'
        f'<div class="sub {t or ""}">{s or "&nbsp;"}</div></div>' for i, l, v, s, t in items)
    st.markdown(f'<div class="metrics">{cards}</div>', unsafe_allow_html=True)


def fmt_p(p: float) -> str:
    return "< 0.0001" if p < 0.0001 else f"= {p:.4f}"


def fpill(level: int) -> str:
    color, label = FRUSTRATION.get(level, (MUTED, "?"))
    return (f'<span class="fpill" style="color:{color};border-color:{color}55;background:{color}14">'
            f'<span class="dot" style="background:{color};margin-right:0"></span>{level}/5 · {label}</span>')


def persona_avatar(p: dict, size: int = 40) -> str:
    icon = PERSONA_ICON.get(p["id"], "person")
    # Snap to the font's optical sizes (20 or 24px) and use a light stroke weight: crisp, not blurry.
    px = 24 if size >= 42 else 20
    axes = f"'FILL' 0, 'wght' 300, 'GRAD' 0, 'opsz' {px}"
    return (f'<div class="avatar" style="width:{size}px;height:{size}px;border-radius:{round(size * 0.27)}px">'
            f'<span class="pi" style="font-size:{px}px;font-variation-settings:{axes}">{icon}</span></div>')


def persona_chips(p: dict) -> str:
    device = "Phone" if p["device"] == "mobile" else "Desktop"
    return f'<span class="chip">{device} · {p["tech_comfort"]} tech comfort · {p["patience"]} patience</span>'


def describe_action(s: dict) -> str:
    a = s["action"]
    if a == "fill_form":
        what = f'Filled {len(s["args"].get("fields", []))} fields'
    elif a == "type":
        what = f'Typed “{html.escape(s["args"].get("text", ""))}” into “{html.escape(s.get("target_label") or "?")}”'
    elif a == "select":
        what = f'Picked “{html.escape(s["args"].get("option", ""))}”'
    elif a == "click":
        lbl = s.get("target_label")
        what = f'Clicked “{html.escape(lbl)}”' if lbl else "Clicked an <i>unlabeled</i> element"
    elif a == "scroll":
        what = f'Scrolled {s["args"].get("direction", "")}'
    elif a in ("finish", "give_up"):
        what = html.escape(s["args"].get("reason", a))
    else:
        what = a.replace("_", " ").capitalize()
    fail = "" if s["ok"] else f'<span class="fail">{ms("error", 14)} {html.escape(s["result"])}</span>'
    return (f'<span>{ms(ACTION_ICON.get(a, "circle"), 15)} {what}</span>{fail}'
            f'<span class="chip" style="margin:0">{html.escape(s.get("page") or "?")}</span>')


def feed_html(steps: list[dict], newest_first: bool = False) -> str:
    # Live view shows the newest thought on top so it's always visible without scrolling.
    ordered = list(reversed(steps)) if newest_first else steps
    parts = ['<div class="feed">']
    for s in ordered:
        latest = " latest" if s is steps[-1] else ""
        parts.append(
            f'<div class="step"><div class="num">{s["step"]}</div><div class="bubble{latest}">'
            f'{fpill(s["frustration"])}<div class="thought">“{html.escape(s["thought"])}”</div>'
            f'<div class="action">{describe_action(s)}</div></div></div>')
    parts.append("</div>")
    return "".join(parts)


def browser_bar(url: str) -> str:
    return (f'<div class="browser"><div class="lights"><span></span><span></span><span></span></div>'
            f'<div class="url">{ms("lock", 13, MUTED)} {html.escape(url)}</div></div>')


def result_banner(rec: dict) -> str:
    icon, label, color = STATUS.get(rec["status"], ("help", rec["status"], MUTED))
    return (f'<div class="banner" style="border-color:{color}55;background:{color}12">'
            f'{ms(icon, 20, color)}<div><b style="color:{TEXT}">{label}</b>'
            f'<span style="color:{TEXT_2}"> · {rec["num_steps"]} steps · {rec["duration_s"]}s · '
            f'avg frustration {rec["avg_frustration"]} · ${rec["cost_usd"]:.3f}</span>'
            f'<div class="meta">{html.escape(rec["end_reason"] or "")}</div></div></div>')


def empty_state(icon: str, title: str, body: str):
    st.markdown(f'<div class="empty">{ms(icon)}<b>{title}</b>{body}</div>', unsafe_allow_html=True)


def style_fig(fig, height: int, legend_bottom: bool = True):
    fig.update_layout(
        template="plotly_white", height=height, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Archivo, sans-serif", color=TEXT_2, size=12), margin=dict(l=8, r=8, t=8, b=8),
        hoverlabel=dict(bgcolor=SURFACE_2, bordercolor=BORDER, font=dict(color=TEXT, family="Archivo")))
    if legend_bottom:
        fig.update_layout(legend=dict(orientation="h", yanchor="top", y=-0.24, x=0, title="", bgcolor="rgba(0,0,0,0)"),
                          margin=dict(l=8, r=8, t=8, b=56))  # room below the x-axis title so they never overlap
    fig.update_xaxes(gridcolor="#ecece9", zerolinecolor=HAIR, linecolor=BORDER)
    fig.update_yaxes(gridcolor="#ecece9", zerolinecolor=HAIR, linecolor=BORDER)
    return fig


def report_for(manifest: dict | None, runs: list[dict], use_llm: bool) -> dict:
    """Build a report, reusing cached LLM output so reruns are free."""
    if manifest:
        path = config.RUNS_DIR / "experiments" / f"{manifest['experiment_id']}_report.json"
    else:
        key = hashlib.sha1(",".join(sorted(r["run_id"] for r in runs)).encode()).hexdigest()[:12]
        path = config.RUNS_DIR / "live_reports" / f"{key}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
    cached = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    rep = analysis.build_report(manifest, runs, use_llm=use_llm, cached=cached)
    if use_llm or "llm" in rep or not path.exists():
        path.write_text(json.dumps(rep, indent=2, ensure_ascii=False, default=float), encoding="utf-8")
    return rep


def experiment_label(e: dict) -> str:
    when = e["experiment_id"][4:19]  # exp-YYYYMMDD-HHMMSS...
    nice = f"{when[4:6]}/{when[6:8]} {when[9:11]}:{when[11:13]}"
    name = e.get("name") or "experiment"
    role = {HEADLINE_EXP: " (headline, current store)", ORIGINAL_EXP: " (first run, original store)",
            REPLICATION_EXP: " (second run, restyled store)"}.get(e["experiment_id"], "")
    name += role
    status = "" if e.get("finished_at") else " · running"
    return f"{name} · {nice} · {len(e['runs'])} sessions{status}"


# ===========================================================================
# PAGE: LIVE RUN - a guided head-to-head race
# ===========================================================================
# One persona uses both designs at the same time. Each ghost runs in its own background thread
# (its own Playwright browser) and writes its progress into a shared dict (race_registry). The page
# only reads that dict and redraws every 0.8 s, so clicks, page changes and reloads can't stop a race.

VTITLE = {"A": "Clean design", "B": "Same store, 4 planted flaws"}
VNAME = {"A": "clean", "B": "flawed"}
FLAW_SHORT = {"F1": "Cart hidden in the footer", "F2": "“Continue” or “Proceed”?",
              "F3": "Unmarked required field", "F4": "Popup covers the button"}
FLAW_EXPLAIN = {
    "F1": "There's no cart link at the top. The only way in is a faint, unlabeled icon in the footer.",
    "F2": "Two identical buttons. “Continue” quietly sends you back to the menu; “Proceed” is checkout.",
    "F3": "Phone is required but has no asterisk, and the error doesn't say which field is wrong.",
    "F4": "A promo banner slides over the Place order button and closes only with a tiny ×.",
}
PHASE_TEXT = {
    "start": ("Opening the browser", "A fresh Chromium window loads the start page."),
    "look": ("Looking", "Screenshot taken. Every visible button, link and field gets a number the ghost can point at."),
    "think": ("Thinking", "Claude reads the screen as this persona and picks one action, explaining why."),
    "act": ("Acting", "Playwright performs the click or typing in the real browser."),
    "done": ("Finished", ""),
}
VERB = {"click": "Clicking", "type": "Typing into", "fill_form": "Filling in the form", "select": "Choosing",
        "scroll": "Scrolling", "go_back": "Going back", "finish": "Declaring it done", "give_up": "Giving up"}


def persona_rules(p: dict) -> str:
    budget = {"low": 12, "medium": 14, "high": 15}[p["patience"]]
    quit_rule = {"low": "quits the moment frustration hits 5", "medium": "quits after two 5s while still stuck",
                 "high": "never rage-quits"}[p["patience"]]
    extra = " · unclear labels cost extra frustration" if p["tech_comfort"] == "low" else ""
    return f"{budget}-step budget · {quit_rule}{extra}"


def lane_html(L: dict, name: str) -> str:
    """Narrator panel under each browser: phase strip, thought, explanation, frustration, flaw callout."""
    ph = L["phase"]
    title, explain = PHASE_TEXT.get(ph, (ph, ""))
    if ph == "act" and L.get("action"):
        title = VERB.get(L["action"], L["action"]) + (f' “{html.escape(L["target"])}”' if L.get("target") else "")
    if ph == "think":
        title = f"Thinking as {html.escape(name)}"
    if ph == "look" and L.get("n_el") is not None:
        explain = f'{L["n_el"]} buttons, links and fields on screen, each numbered so the ghost can point at one.'
    if ph == "done":
        explain = L.get("end", "")
    if L.get("note"):
        explain = f'{explain}<br><span style="color:#b97800">{html.escape(L["note"])}</span>' 
    strip = "".join(f'<span class="{"on" if ph == k else ""}">{k}</span>' for k in ("look", "think", "act"))
    f = L.get("frustration", 1)
    color, word = FRUSTRATION.get(f, (MUTED, ""))
    segs = "".join(f'<i style="background:{color if j < f else "#e9e9e6"}"></i>' for j in range(5))
    trail = "".join(f'<i class="{"bad" if fl else "on"}"></i>' for fl in L["trail"]) + "<i></i>" * max(0, L["budget"] - len(L["trail"]))
    thought = f'<div class="tq">“{html.escape(L["thought"])}”</div>' if L.get("thought") else ""
    flaw = ""
    if L.get("flaw"):
        flaw = (f'<div class="flawcall"><b>{L["flaw"]}</b>{FLAW_SHORT[L["flaw"]]}. '
                f'{FLAW_EXPLAIN[L["flaw"]]}</div>')
    return (f'<div class="narr"><div class="phase {"idle" if ph == "done" else ""}"><span class="pd"></span>'
            f'Step {L.get("step") or "–"} · {title}</div>{thought}'
            f'<div class="exp">{explain}</div>{flaw}'
            f'<div class="fmeter">Frustration <span class="segs">{segs}</span> {f}/5 · {word}</div>'
            '</div>')


@st.cache_resource
def can_open_windows() -> bool:
    """One-time check: can this dashboard process open a visible Chromium window?"""
    from playwright.sync_api import sync_playwright
    result = {}

    def probe():  # Playwright's sync API needs a thread without an asyncio loop
        try:
            with sync_playwright() as p:
                p.chromium.launch(headless=False, args=["--window-position=-2400,-2400"]).close()
            result["ok"] = True
        except Exception:
            result["ok"] = False
    t = threading.Thread(target=probe)
    t.start(); t.join(timeout=20)
    return result.get("ok", False)


@st.cache_resource
def race_registry() -> dict:
    """Races live here, outside any one page run, so clicks, page changes and reloads don't kill them.

    Streamlit reruns the whole script on every interaction. If the race ran inside the script (as it
    used to), the first click stopped it. Now two background threads drive the browsers and write
    into this dict, and the page only *reads* it and redraws every ~0.8 s.
    """
    return {}


def apply_event(L: dict, kind: str, info, variant: str | None):
    """Fold one event from a ghost into its lane's state (called from the worker thread, under a lock)."""
    if kind == "look":
        L.update(phase="look", step=info["step"], n_el=info["n_elements"], thought=None, flaw=None,
                 url_now=info["url"], shot=info["screenshot"])
    elif kind == "think":
        L.update(phase="think", frustration=info["frustration"])
    elif kind == "act":
        L.update(phase="act", action=info["action"], target=info.get("target"), thought=info["thought"],
                 frustration=info["frustration"], flaw=None)  # flaw is set on "step" (needs the page tag)
    elif kind == "step":
        L["seen_cart"] = L.get("seen_cart") or info.get("page") == "cart"
        fl = analysis.flaw_hint(info, variant, L["seen_cart"])
        L.update(frustration=info["frustration"], flaw=fl)
        L["trail"].append(fl)
        if not info["ok"] and info["action"] not in ("finish", "give_up"):
            L["thought"] = (L.get("thought") or "") + f"  (That didn't work: {info['result']})"
    elif kind == "note":
        L["note"] = info.get("text")


def race_worker(race: dict, v: str, headed: bool):
    """Runs in a background thread: drives one browser and records progress into the shared race dict."""
    L, lock, variant = race["lanes"][v], race["lock"], race["variant_of"][v]

    def on_phase(name, info):
        with lock:
            apply_event(L, name, info, variant)

    def on_step(entry, record):
        with lock:
            apply_event(L, "step", entry, variant)
    try:
        rec = run_ghost(race["persona"], race["goal"], L["url"], variant=variant, brain_cls=ClaudeBrain,
                        headless=not headed, on_phase=on_phase, on_step=on_step)
        with lock:
            L.update(phase="done", status=rec["status"], rec=rec, url_now=rec["final_url"], shot=rec["final_screenshot"],
                     end=f'{STATUS.get(rec["status"], ("", rec["status"], ""))[1]} after {rec["num_steps"]} steps · '
                         f'{rec["duration_s"]:.0f}s · {rec.get("end_reason") or ""}')
    except Exception as e:  # surface the error in that lane instead of killing the page
        first = str(e).strip().splitlines()[0] if str(e).strip() else type(e).__name__
        with lock:
            L.update(phase="done", status="error", end=f"Stopped unexpectedly: {first[:220]}")
    finally:
        with lock:
            L["finished"] = True
            race["done"] = all(x.get("finished") for x in race["lanes"].values())


def start_race(p: dict, goal: str, urls: dict, variant_of: dict, headed: bool) -> str:
    rid = f"race-{int(time.time())}-{p['id']}"
    budget = {"low": 12, "medium": 14, "high": 15}[p["patience"]]
    race = {"id": rid, "persona": p, "goal": goal, "variant_of": variant_of, "lock": threading.Lock(),
            "done": False, "started": time.time(),
            "lanes": {v: {"phase": "start", "trail": [], "budget": budget, "frustration": 1, "step": None,
                          "status": "running", "rec": None, "url": urls[v], "url_now": urls[v], "shot": None}
                      for v in ("A", "B")}}
    race_registry()[rid] = race
    for v in ("A", "B"):
        threading.Thread(target=race_worker, args=(race, v, headed), daemon=True).start()
    return rid


def render_lanes(race: dict):
    p, mobile = race["persona"], race["persona"]["device"] == "mobile"
    with race["lock"]:
        lanes = {v: dict(L, trail=list(L["trail"])) for v, L in race["lanes"].items()}  # snapshot
    cols = st.columns(2, gap="large")
    for v, col in zip(("A", "B"), cols):
        L = lanes[v]
        var = race["variant_of"][v]
        title = VTITLE.get(var, f"Version {v}")
        label = "running" if L["status"] == "running" else STATUS.get(L["status"], ("", L["status"], ""))[1]
        with col:
            st.markdown(f'<div class="lane-h"><span class="vtag {var or v}">{var or v}</span>{title}<span class="st2">{label}</span></div>'
                        + browser_bar(L["url_now"]), unsafe_allow_html=True)
            if L.get("shot") and (config.RUNS_DIR / L["shot"]).exists():
                st.image(str(config.RUNS_DIR / L["shot"]), width=330 if mobile else "stretch")
            else:
                st.markdown('<div class="empty" style="border-top:none">Opening the browser…</div>', unsafe_allow_html=True)
            st.markdown(lane_html(L, p["name"]), unsafe_allow_html=True)


@st.fragment(run_every=0.8)
def live_race_view(rid: str):
    """Redraws just this part of the page every 0.8 s while the race runs."""
    race = race_registry().get(rid)
    if not race:
        return
    render_lanes(race)
    if race["done"]:
        st.rerun()  # leave the auto-refreshing view and show the finished race with its replays


def finished_race_view(race: dict):
    p = race["persona"]
    lanes = race["lanes"]
    for L in lanes.values():  # make both runs available on the Report page too
        if L.get("rec") and L["rec"]["run_id"] not in st.session_state.live_runs:
            st.session_state.live_runs.append(L["rec"]["run_id"])
    st.markdown(race_recap(p, lanes, race["variant_of"]), unsafe_allow_html=True)
    recs = {v: lanes[v].get("rec") for v in ("A", "B") if lanes[v].get("rec")}
    if recs:
        section("", "Go over the race", "step through either run: click a step, use ← →, or press Play")
        tabs = st.tabs([f"Replay {race['variant_of'][v]} · {VNAME[race['variant_of'][v]]}" if race["variant_of"][v] else f"Replay {v}"
                        for v in recs])
        for tab, (v, rec) in zip(tabs, recs.items()):
            with tab:
                page = player_html(rec["run_id"])
                if page:
                    components.html(page, height=520, scrolling=False)
    for v in ("A", "B"):
        if lanes[v]["status"] == "error":
            st.warning(f'Lane {v}: {lanes[v].get("end")}', icon=":material/error:")


def page_live():
    page_header("Step 1 of 3 · Watch", "Race two designs, live",
                "One AI tester, two versions of the same site, at the same time. Watch where one flows and the "
                "other breaks, with every look, thought and click explained as it happens.")

    reg = race_registry()
    rid = st.session_state.get("race_id")
    if rid not in reg:
        rid = None
    if rid is None:  # after a full reload, reattach to a race that is still running
        running = [r for r in reg.values() if not r["done"]]
        if running:
            rid = st.session_state.race_id = max(running, key=lambda r: r["started"])["id"]

    if rid:
        race = reg[rid]
        p = race["persona"]
        top_l, top_r = st.columns([3, 1])
        top_l.markdown(f'<div class="who-card">{persona_avatar(p, 44)}<div><div class="wn">{html.escape(p["name"])}, '
                       f'{p["age"]} · <span style="font-weight:400">{html.escape(race["goal"])}</span></div>'
                       f'<div class="wr">{persona_rules(p)}</div></div></div>', unsafe_allow_html=True)
        if race["done"]:
            if top_r.button("Start a new race", icon=":material/flag:", width="stretch"):
                st.session_state.race_id = None
                st.rerun()
            finished_race_view(race)
        else:
            top_r.caption("Running in the background: you can click around or switch pages, it keeps going.")
            live_race_view(rid)
        return

    # ---- setup: the three choices, explained -------------------------------------------------
    st.markdown('<div class="mini">Who tests</div>', unsafe_allow_html=True)
    pid = st.pills("Persona", options=[p["id"] for p in PERSONAS], selection_mode="single", default="margaret",
                   format_func=lambda i: f':material/{PERSONA_ICON.get(i, "person")}: {PERSONA_BY_ID[i]["name"]}',
                   label_visibility="collapsed") or "margaret"
    p = PERSONA_BY_ID[pid]
    c1, c2 = st.columns([1, 1.25], gap="large")
    with c1:
        st.markdown(f'<div class="who-card">{persona_avatar(p, 44)}<div><div class="wn">{html.escape(p["name"])}, '
                    f'{p["age"]}</div><div class="wd2">{html.escape(p["description"])}</div>'
                    f'<div>{persona_chips(p)}</div><div class="wr" style="margin-top:8px">{persona_rules(p)}</div></div></div>',
                    unsafe_allow_html=True)
        st.write("")
        st.markdown('<div class="mini">The task</div>', unsafe_allow_html=True)
        goal = st.text_input("Goal", value=GT["goal"], label_visibility="collapsed")
    with c2:
        st.markdown('<div class="mini">Which designs</div>', unsafe_allow_html=True)
        # Online, the ghosts only visit the bundled store: a hosted server shouldn't browse arbitrary URLs.
        mode = "CampusEats A vs B" if ONLINE else (
            st.segmented_control("Sites", ["CampusEats A vs B", "Your own two URLs"], default="CampusEats A vs B",
                                 label_visibility="collapsed") or "CampusEats A vs B")
        if mode == "CampusEats A vs B":
            url_a, url_b, var_a, var_b = URLS["A"], URLS["B"], "A", "B"
            d1, d2 = st.columns(2, gap="small")
            d1.markdown('<div class="dcard"><div class="dh"><span class="vtag A">A</span>Clean design</div><ul>'
                        '<li>Labeled cart with a count, top right</li><li>“View cart →” right after adding</li>'
                        '<li>One clear Checkout button</li><li>Short 4-field checkout</li></ul></div>',
                        unsafe_allow_html=True)
            d2.markdown('<div class="dcard b"><div class="dh"><span class="vtag B">B</span>Watch for</div><ul>'
                        + "".join(f'<li><b>{k}</b> {v}</li>' for k, v in FLAW_SHORT.items()) + '</ul></div>',
                        unsafe_allow_html=True)
        else:
            url_a = st.text_input("Version A URL", placeholder="https://your-site.com")
            url_b = st.text_input("Version B URL", placeholder="https://staging.your-site.com")
            var_a = var_b = None
            st.caption("Ghosts stay on each site's own domain. Order checking and flaw callouts only work on CampusEats.")
        cost, secs, _ = past_run_averages()
        # Only offer visible windows if this process can actually open one (it can't when the
        # dashboard was started without desktop access, e.g. from a background service).
        headed = False
        if not ONLINE and can_open_windows():
            headed = st.toggle("Also open the two browser windows on this computer", value=False)
        ready = bool(goal) and (url_a or "").startswith("http") and (url_b or "").startswith("http")
        if spend_gate("live", sessions=2):
            setup = browser_setup()
            if not setup["ready"]:
                st.caption("Getting the browser ready on the server (first visit after a restart takes about a "
                           "minute)…" + (f" Last message: {setup['note']}" if setup["note"] else ""))
                if st.button("Check again", icon=":material/refresh:"):
                    st.rerun()
            elif st.button(f"Start the race · about ${2 * cost:.2f}, {secs / 60:.1f} min", type="primary",
                           icon=":material/flag:", disabled=not ready, width="stretch"):
                if ONLINE:
                    record_sessions(2)
                st.session_state.race_id = start_race(p, goal, {"A": url_a, "B": url_b}, {"A": var_a, "B": var_b}, headed)
                st.rerun()

    st.write("")
    empty_state("flag", "Ready when you are",
                "Pick a persona and press Start. Both ghosts run at once in the background; the race takes about a minute, "
                "and you can replay both runs step by step when it ends.")


def race_recap(p: dict, lanes: dict, variant_of: dict) -> str:
    """Verdict + side-by-side table. Works for A vs B, B vs C, or two custom URLs."""
    recs = {v: lanes[v].get("rec") for v in ("A", "B")}
    if not all(recs.values()):
        return '<div class="verdict">The race didn’t finish cleanly <em>· check the lanes above</em></div>'
    tag = {v: variant_of[v] or v for v in ("A", "B")}
    L, R = recs["A"], recs["B"]
    okL, okR = L["status"] == "success", R["status"] == "success"
    name = html.escape(p["name"])
    if okL and not okR:
        verdict = f'{name} finished {tag["A"]} and <em>gave up on {tag["B"]}</em>'
    elif okR and not okL:
        verdict = f'{name} gave up on {tag["A"]} but <em>finished {tag["B"]}</em>'
    elif okL and okR and R["num_steps"] != L["num_steps"]:
        slow, fast = ("B", "A") if R["num_steps"] > L["num_steps"] else ("A", "B")
        verdict = (f'Both orders went through, but {tag[slow]} cost {name} '
                   f'<em>{abs(R["num_steps"] - L["num_steps"])} extra steps</em>')
    elif okL and okR:
        verdict = f"Both designs worked equally well <em>for {name}</em>"
    else:
        verdict = "Neither run completed cleanly <em>· try another persona</em>"

    def flaws(v):
        if variant_of[v] != "B":
            return "–"
        hit = sorted({f for f in lanes[v]["trail"] if f})
        return ", ".join(hit) if hit else "none"
    st_ = lambda r: STATUS.get(r["status"], ("", r["status"], ""))[1]
    rows = [
        ("Outcome", st_(L), st_(R)),
        ("Steps", L["num_steps"], R["num_steps"]),
        ("Peak frustration", f'{L.get("max_frustration") or "–"}/5', f'{R.get("max_frustration") or "–"}/5'),
        ("Time", f'{L["duration_s"]:.0f}s', f'{R["duration_s"]:.0f}s'),
        ("Planted flaws hit", flaws("A"), flaws("B")),
    ]
    head = lambda v: f'{tag[v]} · {VNAME.get(variant_of[v], "")}'.rstrip(" ·")
    grid = (f'<div class="rh"></div><div class="rh">{head("A")}</div><div class="rh">{head("B")}</div>'
            + "".join(f'<div class="rk">{k}</div><div>{a}</div><div>{b}</div>' for k, a, b in rows))
    return f'<div class="verdict">{verdict}</div><div class="recap">{grid}</div>'


# ===========================================================================
# PAGE: REPORT - a short, ordered read: numbers -> findings -> evidence -> replay -> raw data
# ===========================================================================

PAST = {"click": "Clicked", "type": "Typed into", "fill_form": "Filled in the form", "select": "Chose",
        "scroll": "Scrolled", "go_back": "Went back", "finish": "Finished", "give_up": "Gave up"}


def step_label(s: dict) -> str:
    verb = PAST.get(s["action"], s["action"])
    if s["action"] == "fill_form":
        return f'Filled {len(s["args"].get("fields", []))} form fields'
    if s["action"] == "scroll":
        return f'Scrolled {s["args"].get("direction", "")}'.strip()
    if s.get("target_label"):
        return f'{verb} “{s["target_label"]}”'
    return verb


@st.cache_data(show_spinner=False)
def player_html(run_id: str) -> str | None:
    """The session player with screenshots inlined (downsized JPEGs, so the page stays light)."""
    from PIL import Image
    import io
    r = analysis.load_run(run_id)
    if not r or not r["steps"]:
        return None
    steps, seen_cart = [], False
    for s in r["steps"]:
        seen_cart = seen_cart or s.get("page") == "cart"
        try:
            im = Image.open(config.RUNS_DIR / s["screenshot"]).convert("RGB")
            im.thumbnail((1000, 1000))
            buf = io.BytesIO(); im.save(buf, "JPEG", quality=80)
            img = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
        except OSError:
            img = ""
        steps.append({"step": s["step"], "url": s["url"], "page": s.get("page"), "thought": s["thought"],
                      "label": step_label(s), "ok": s["ok"], "result": s.get("result"),
                      "obstacle": s.get("obstacle"), "frustration": s["frustration"],
                      "flaw": analysis.flaw_hint(s, r.get("variant"), seen_cart), "img": img})
    data = {"steps": steps, "mobile": r["persona"].get("device") == "mobile"}
    tpl = (config.ROOT / "ui" / "player.html").read_text(encoding="utf-8")
    return tpl.replace("__DATA__", json.dumps(data, ensure_ascii=False))


def key_findings(rep: dict, rows: pd.DataFrame) -> list[tuple[str, str, str]]:
    """Three plain-language findings computed from the data: where, who, and what."""
    out = []
    # 1) Where: the biggest single drop between two consecutive funnel stages.
    worst = None
    for v, stages in rep["funnel"].items():
        for a, b in zip(stages, stages[1:]):
            drop = a["pct"] - b["pct"]
            if worst is None or drop > worst[0]:
                worst = (drop, v, a["stage"], b["stage"], b["pct"])
    if worst and worst[0] > 0:
        drop, v, a, b, pct = worst
        who = f"Variant {v}" if v in ("A", "B") else "Sessions"
        out.append(("Where they drop", f"{a.title()} → {b.title()}",
                    f"{who} loses {drop:.0f} points of sessions at this step; only {pct:.0f}% get past it."))
    else:
        out.append(("Where they drop", "No drop-off", "Every session that started reached the last page."))
    # 2) Who: the persona and design with the lowest success, ties broken by frustration.
    pb = sorted(rep["persona_breakdown"], key=lambda r: (r["success_rate"], -r["avg_frustration"]))
    if pb:
        w = pb[0]
        name = w["persona"].split(" ", 1)[-1]
        v = f' on {w["variant"]}' if w["variant"] in ("A", "B") else ""
        out.append(("Who struggles most", f"{name}{v}",
                    f'{100 * w["success_rate"]:.0f}% success, {w["gave_up"]} of {w["runs"]} gave up, '
                    f'average frustration {w["avg_frustration"]:.1f}/5.'))
    # 3) What: the top issue (needs the LLM pass), else a prompt to run it.
    issues = [(v, i) for v, lst in rep.get("llm", {}).get("issues", {}).items() for i in lst]
    if issues:
        sev = {"high": 0, "medium": 1, "low": 2}
        v, top = sorted(issues, key=lambda x: (sev.get(x[1]["severity"], 3), -len(x[1]["run_ids"])))[0]
        q = f' “{top["quotes"][0]}”' if top.get("quotes") else ""
        out.append(("Biggest issue", top["title"], f'Seen in {len(top["run_ids"])} sessions.{q}'))
    else:
        out.append(("Biggest issue", "Not analyzed yet", "Run the issue analysis below to group every thought into issues."))
    return out


def page_report():
    page_header("Step 3 of 3 · Diagnose", "Where did people struggle?",
                "Three findings, the evidence behind them, and a replay of any session.")

    exps = analysis.list_experiments()
    # Headline first (it was recorded on today's store, so the replays match); the rest newest-first.
    exps = sorted(exps, key=lambda e: e["experiment_id"] != HEADLINE_EXP)
    sources = {}
    for e in exps[:1]:
        sources[experiment_label(e)] = ("exp", e)
    if st.session_state.live_runs:
        sources["This session's live races"] = ("live", None)
    for e in exps[1:]:
        sources[experiment_label(e)] = ("exp", e)
    sources["Recent live runs (last 20)"] = ("recent", None)
    src_label = st.selectbox("Data", list(sources), key="report_src", label_visibility="collapsed")
    kind, manifest = sources[src_label]
    if kind == "exp":
        runs = [r for r in (analysis.load_run(x["run_id"]) for x in manifest["runs"]) if r]
    elif kind == "live":
        runs = [r for r in (analysis.load_run(x) for x in st.session_state.live_runs) if r]
    else:
        runs = [r for r in analysis.load_all_runs() if not r.get("experiment_id")][:20]
    if not runs:
        empty_state("monitoring", "Nothing to report yet", "Run some ghosts on the Live run page first.")
        return

    rep = report_for(manifest, runs, use_llm=False)
    rows = pd.DataFrame(rep["rows"])
    variants = sorted(rows["variant"].unique())

    # ---- 2. findings ------------------------------------------------------------------------
    section("", "Key findings")
    st.markdown('<div class="hyps">' + "".join(
        f'<div class="hyp"><div class="hk">{html.escape(k)}</div><div class="ht">{html.escape(t)}</div>'
        f'<div class="he">{html.escape(d)}</div></div>' for i, (k, t, d) in enumerate(key_findings(rep, rows)))
        + '</div>', unsafe_allow_html=True)

    # ---- 3. evidence: where sessions drop off ------------------------------------------------
    if rep["funnel"]:  # custom sites have no known funnel pages
        section("", "Where sessions drop off")
        frows = [{"Stage": s["stage"].title(), "Variant": f"Variant {v}" if v in ("A", "B") else "Sessions",
                  "Reached": s["pct"]} for v, stages in rep["funnel"].items() for s in stages]
        ff = px.bar(pd.DataFrame(frows), x="Stage", y="Reached", color="Variant", barmode="group",
                    color_discrete_map={f"Variant {k}": c for k, c in VARIANT_COLORS.items()} | {"Sessions": TEXT})
        ff.update_traces(marker_line_width=0, hovertemplate="%{x}: %{y:.0f}% reached<extra></extra>")
        ff.update_layout(bargap=0.4, bargroupgap=0.1, barcornerradius=2)
        ff.update_yaxes(title="", ticksuffix="%", range=[0, 105]); ff.update_xaxes(title="")
        st.plotly_chart(style_fig(ff, 280), width="stretch", config={"displayModeBar": False})
    tl = pd.DataFrame(analysis.frustration_timeline(runs))
    tl["variant_label"] = tl["variant"].map(lambda v: f"Variant {v}" if v in ("A", "B") else "Sessions")

    # ---- 4. replay one session ----------------------------------------------------------------
    section("", "Replay a session")
    ordered = sorted(runs, key=lambda r: (r.get("variant") or "", r["persona"]["name"], r["run_id"]))
    label_of = {}
    for r in ordered:
        same = [x["run_id"] for x in ordered if x["persona"]["id"] == r["persona"]["id"] and x.get("variant") == r.get("variant")]
        st_word = STATUS.get(r["status"], ("", r["status"], ""))[1].lower()
        label_of[r["run_id"]] = (f'{r["persona"]["name"]} · Variant {r.get("variant") or "–"}'
                                 + (f' · run {same.index(r["run_id"]) + 1}' if len(same) > 1 else "")
                                 + f' · {st_word}, {r["num_steps"]} steps')
    # Default to the most eventful session (most frustrating), which is usually the one worth seeing.
    default = max(runs, key=lambda r: (r.get("max_frustration") or 0, r["num_steps"]))["run_id"]
    opts = list(label_of)
    rid = st.selectbox("Session", opts, index=opts.index(default), format_func=lambda x: label_of[x],
                       key="replay_pick", label_visibility="collapsed")
    page = player_html(rid)
    if page:
        components.html(page, height=520, scrolling=False)

    # ---- 5. issues -------------------------------------------------------------------------
    section("", "Usability issues")
    if "llm" not in rep:
        st.caption("Claude reads every thought from these sessions and groups them into ranked issues with quotes "
                   "(about $0.05, cached afterwards).")
        if spend_gate("issues") and st.button("Find usability issues", icon=":material/auto_awesome:"):
            with st.spinner("Reading the ghosts' thoughts…"):
                report_for(manifest, runs, use_llm=True)
            st.rerun()
    else:
        match = {("B", m["issue_index"]): m["flaw_id"] for m in rep["llm"].get("matches_B", [])}
        quiet = [v for v, lst in rep["llm"]["issues"].items() if not lst]
        for v, issues in rep["llm"]["issues"].items():
            for i, iss in enumerate(issues):
                tag = match.get((v, i))
                tag_html = (f'<span class="fid">{tag}</span>' if tag and tag != "NONE"
                            else '<span class="fid new">Not planted</span>' if tag == "NONE" else "")
                q = f'<div class="q">“{html.escape(iss["quotes"][0])}”</div>' if iss.get("quotes") else ""
                where = f'Variant {v} · ' if v in ("A", "B") else ""
                st.markdown(
                    f'<div class="issue"><div class="top"><span class="sev {iss["severity"]}">{iss["severity"]}</span>'
                    f'<span class="title">{html.escape(iss["title"])}</span>{tag_html}</div>'
                    f'<div class="meta">{where}{html.escape(iss["page"])} · {len(iss["run_ids"])} sessions</div>{q}</div>',
                    unsafe_allow_html=True)
        if quiet:
            st.caption("No issues surfaced on " + " or ".join(f"Variant {v}" for v in quiet) + ".")

    # ---- 6. everything else, folded away --------------------------------------------------------
    with st.expander("More: frustration over time, every journey, raw data"):
        d = tl.groupby(["variant_label", "step"], as_index=False).agg(
            frustration=("frustration", "mean"), sessions=("run_id", "nunique"))
        lf = px.line(d, x="step", y="frustration", color="variant_label", markers=True,
                     color_discrete_map={f"Variant {k}": c for k, c in VARIANT_COLORS.items()} | {"Sessions": TEXT},
                     hover_data={"sessions": True, "variant_label": False})
        lf.update_traces(line=dict(width=2), marker=dict(size=8, line=dict(color=SURFACE, width=1.5)))
        style_fig(lf, 260)
        lf.update_layout(yaxis=dict(range=[0.8, 5.2], dtick=1, title="Average frustration"), xaxis=dict(dtick=1, title="Step"))
        st.plotly_chart(lf, width="stretch", config={"displayModeBar": False})
        tl["mood"] = tl["frustration"].map(lambda f: f"{f}/5 {FRUSTRATION[f][1].lower()}")
        tl["row"] = tl["run_id"].map(label_of)
        fig = go.Figure()
        for r in ordered:
            g = tl[tl["run_id"] == r["run_id"]]
            fig.add_trace(go.Scatter(x=g["step"], y=g["row"], mode="lines", line=dict(color=HAIR, width=2),
                                     hoverinfo="skip", showlegend=False))
        for lvl in range(1, 6):
            g = tl[tl["frustration"] == lvl]
            if not g.empty:
                fig.add_trace(go.Scatter(
                    x=g["step"], y=g["row"], mode="markers", name=f"{lvl} · {FRUSTRATION[lvl][1]}",
                    marker=dict(size=10, color=FRUSTRATION[lvl][0], line=dict(color=SURFACE, width=1.5)),
                    customdata=g[["page", "thought", "mood"]].values,
                    hovertemplate="<b>Step %{x}</b> · %{customdata[0]} · %{customdata[2]}<br><i>%{customdata[1]}</i><extra></extra>"))
        style_fig(fig, max(240, 24 * len(runs) + 80), legend_bottom=False)
        fig.update_layout(legend=dict(title="Frustration", orientation="v", x=1.01, y=1),
                          xaxis=dict(title="Step", dtick=1),
                          yaxis=dict(title="", categoryorder="array", categoryarray=[label_of[r["run_id"]] for r in ordered][::-1]))
        st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
        st.dataframe(pd.DataFrame(rep["persona_breakdown"]), width="stretch", hide_index=True,
                     column_config={"success_rate": st.column_config.ProgressColumn("Success", format="percent",
                                                                                    min_value=0, max_value=1)})
        st.dataframe(rows[["persona", "variant", "status", "success", "steps", "duration_s", "avg_frustration",
                           "max_frustration", "end_reason", "cost_usd"]], width="stretch", hide_index=True)
        st.caption("Usability score = 50% task success + 30% calm (1 − (avg frustration − 1)/4) + 20% efficiency "
                   "(best path ÷ average successful path). Success is verified from the placed order.")


# ===========================================================================
# PAGE: A/B EXPERIMENT
# ===========================================================================

def page_ab():
    page_header("Step 2 of 3 · Compare", "Clean vs flawed: does the UX matter?",
                "Every persona tries both versions several times. Stats tell us whether the gap is real.")

    # Online, full experiments are left to local runs: 30 sessions take ~13 minutes and most of the budget.
    if not ONLINE:
        with st.expander("Run a new experiment", icon=":material/science:"):
            sel = st.pills("Personas", [p["id"] for p in PERSONAS], selection_mode="multi",
                           default=[p["id"] for p in PERSONAS], key="ab_personas",
                           format_func=lambda pid: f":material/{PERSONA_ICON.get(pid, 'person')}: {PERSONA_BY_ID[pid]['name']}")
            sel = sel or []
            n = st.number_input("Sessions per persona per variant", 1, 10, 3)
            total = len(sel) * 2 * int(n)
            cost, secs, based = past_run_averages()
            st.caption(f"{total} sessions · about ${cost * total:.2f} and {total * (secs + 4) / 60:.0f} min "
                       f"({'based on ' + str(based) + ' past runs' if based else 'rough guess'}). Keep this tab open "
                       f"while it runs. For long runs the command line is sturdier: "
                       f"`python scripts/run_experiment.py --n {n} --analyze`.")
            if spend_gate("experiment", sessions=total) and st.button(f"Start {total} sessions", type="primary", icon=":material/play_arrow:", disabled=not sel):
                bar = st.progress(0.0, text="Starting…")
                log = st.empty()
                lines = []

                def on_done(i, tot, rec):
                    p = rec["persona"]
                    label = STATUS.get(rec["status"], ("", rec["status"], ""))[1]
                    lines.append(f'{p["name"]} · Variant {rec["variant"]} · {label} · {rec["num_steps"]} steps')
                    bar.progress(i / tot, text=f"{i} of {tot} sessions done")
                    log.markdown("  \n".join(lines[-8:]))

                def on_crash(i, tot, job, e):
                    lines.append(f"{job[0]} · Variant {job[1]} · stopped unexpectedly")
                    bar.progress(i / tot, text=f"{i} of {tot} sessions done")

                m = run_plan(sel, ["A", "B"], int(n), GT["goal"], name="dashboard", on_done=on_done, on_crash=on_crash)
                st.success("Experiment finished. It's selected below.", icon=":material/check_circle:")
                st.session_state["ab_pick"] = m["experiment_id"]

    exps = [e for e in analysis.list_experiments() if {"A", "B"} <= set(e.get("variants", []))]
    if not exps:
        empty_state("science", "No experiments yet",
                    "Start one above, or run <code>python scripts/run_experiment.py</code> from the terminal.")
        return
    ids = [e["experiment_id"] for e in exps]
    # Open on the headline experiment (the one the Overview reports), unless the user just picked another.
    default = (ids.index(st.session_state["ab_pick"]) if st.session_state.get("ab_pick") in ids
               else ids.index(HEADLINE_EXP) if HEADLINE_EXP in ids else 0)
    pick = st.selectbox("Experiment", ids, index=default, label_visibility="collapsed",
                        format_func=lambda i: experiment_label(next(e for e in exps if e["experiment_id"] == i)))
    manifest = next(e for e in exps if e["experiment_id"] == pick)
    runs = [r for r in (analysis.load_run(x["run_id"]) for x in manifest["runs"]) if r]
    rep = report_for(manifest, runs, use_llm=False)
    ab = rep.get("ab")
    if not ab or "error" in ab:
        empty_state("hourglass_empty", "Waiting for both variants", "This experiment doesn't have sessions on A and B yet.")
        return

    A, B, t = ab["per_arm"]["A"], ab["per_arm"]["B"], ab["success_test"]
    fd = rep.get("flaw_detection")
    metrics([
        ("task_alt", "Success · Variant A", f'{100 * A["success_rate"]:.0f}%', f'{A["successes"]} of {A["n"]} sessions', None),
        ("task_alt", "Success · Variant B", f'{100 * B["success_rate"]:.0f}%',
         f'{-100 * t["diff"]:+.0f} pts vs A', "bad" if t["diff"] > 0 else "good"),
        ("functions", "p-value (z-test)", f'{t["p_value"]:.3f}' if t["p_value"] >= 0.001 else "< 0.001",
         "Significant at α = 0.05" if t["significant"] else "Not significant", "good" if t["significant"] else None),
        ("target", "Flaw detection", f'{100 * fd["detection_rate"]:.0f}%' if fd else "–",
         f'{len(fd["detected"])} of {len(fd["per_flaw"])} planted flaws' if fd else "Not run yet", None),
    ])

    # ---- the answer, in one line ------------------------------------------------------------
    verdict = (f'B converted {100 * t["diff"]:.0f} points worse than A, unlikely to be chance (Fisher p {fmt_p(t["fisher_p"])})'
               if t["fisher_p"] < 0.05 else
               f'B converted {100 * t["diff"]:.0f} points worse than A, but with this many sessions that could be chance '
               f'(Fisher p {fmt_p(t["fisher_p"])})')
    st.markdown(f'<div class="verdict" style="font-size:22px">{verdict}</div>', unsafe_allow_html=True)

    # ---- one chart: who struggled -------------------------------------------------------------
    section("", "Success by persona")
    pb = pd.DataFrame(rep["persona_breakdown"])
    pb["Variant"] = pb["variant"].map(lambda v: f"Variant {v}")
    pb["persona"] = pb["persona"].str.split(" ", n=1).str[-1]  # drop the emoji from the label
    bf = px.bar(pb, x="persona", y="success_rate", color="Variant", barmode="group", text_auto=".0%",
                color_discrete_map={f"Variant {k}": c for k, c in VARIANT_COLORS.items()},
                hover_data=["runs", "avg_steps", "avg_frustration"])
    bf.update_traces(marker_line_width=0, textposition="outside", textfont=dict(size=11, color=TEXT_2))
    style_fig(bf, 280)
    bf.update_layout(yaxis=dict(tickformat=".0%", range=[0, 1.2], title=""), xaxis_title="", bargap=0.35)
    st.plotly_chart(bf, width="stretch", config={"displayModeBar": False})

    # ---- planted flaws, as a short list ---------------------------------------------------------
    section("", "Did the ghosts find the planted flaws?")
    if not fd:
        st.caption("Claude extracts issues from the ghosts' thoughts without seeing the answer key, then a separate "
                   "call matches them to the four planted flaws.")
        if spend_gate("flaws") and st.button("Run flaw detection", icon=":material/auto_awesome:"):
            with st.spinner("Extracting issues and matching them to the planted flaws…"):
                report_for(manifest, runs, use_llm=True)
            st.rerun()
    else:
        st.markdown('<div class="cov">' + "".join(
            f'<div class="cr"><span class="fid">{f["id"]}</span><span class="cn">{html.escape(f["name"])}</span>'
            f'<span class="cb"><i style="width:{100 * f["run_coverage"]:.0f}%"></i></span>'
            f'<span class="cv">{"missed" if not f["detected"] else f"{100 * f["run_coverage"]:.0f}%"}</span></div>'
            for f in fd["per_flaw"]) + '</div>', unsafe_allow_html=True)
        extra = (" Also found on B but not planted: " + "; ".join(fd["unplanned_issues"]) + ".") if fd["unplanned_issues"] else ""
        st.caption(f"Share of B sessions where each flaw came up.{extra}")

    # ---- everything statistical, folded away --------------------------------------------------
    with st.expander("Statistics in detail"):
        fmt = lambda x, d=1: "–" if x is None else f"{x:.{d}f}"
        table = pd.DataFrame({
            "Metric": ["Sessions (planned)", "Success rate", "Steps, successful sessions", "Avg frustration (1-5)",
                       "Avg time (s)", "Gave up", "Claimed success but didn't"],
            "Variant A": [f'{A["n"]} ({ab["srm"]["planned"].get("A")})', f'{100 * A["success_rate"]:.0f}%',
                          fmt(A["avg_steps_success"]), fmt(A["avg_frustration"], 2), fmt(A["avg_duration_s"]),
                          str(A["gave_up"]), str(A["claim_mismatches"])],
            "Variant B": [f'{B["n"]} ({ab["srm"]["planned"].get("B")})', f'{100 * B["success_rate"]:.0f}%',
                          fmt(B["avg_steps_success"]), fmt(B["avg_frustration"], 2), fmt(B["avg_duration_s"]),
                          str(B["gave_up"]), str(B["claim_mismatches"])],
        })
        st.dataframe(table, width="stretch", hide_index=True)
        stat_rows = [
            ("Two-proportion z-test", f"z = {t['z']:.2f}, p {fmt_p(t['p_value'])}"),
            ("Fisher's exact test", f"p {fmt_p(t['fisher_p'])} (the safer test at this sample size)"),
            ("Difference A − B, 95% CI", f"{100 * t['diff']:+.1f} pts [{100 * t['ci_low']:+.1f}, {100 * t['ci_high']:+.1f}]"),
        ]
        for name, key in (("Steps, successful sessions · Welch t-test", "steps_test"),
                          ("Average frustration · Welch t-test", "frustration_test")):
            w = ab[key]
            if w["p_value"] is not None:
                stat_rows.append((name, f"A {w['mean_a']:.2f} vs B {w['mean_b']:.2f}, p {fmt_p(w['p_value'])}"))
        s_ = ab["srm"]
        stat_rows.append(("Sample ratio check", ("passed" if s_["ok"] else "MISMATCH") +
                          f" · planned {s_['planned']['A']}/{s_['planned']['B']}, got {s_['observed']['A']}/{s_['observed']['B']}"))
        st.markdown("".join(
            f'<div style="display:flex;gap:16px;padding:6px 0;font-size:14px"><span style="color:{TEXT_2};min-width:280px">{k}</span>'
            f'<span>{v}</span></div>' for k, v in stat_rows), unsafe_allow_html=True)


# ===========================================================================
# Robustness of the frustration rules (ghost/sensitivity.py) + persona evidence
# ===========================================================================

@st.cache_data
def load_sensitivity(exp_id: str) -> dict | None:
    path = config.RUNS_DIR / "experiments" / f"{exp_id}_sensitivity.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def robustness_block(compact: bool = False):
    """Are the frustration thresholds arbitrary? Replays of every recorded session under 48 rulebooks."""
    sens = load_sensitivity(HEADLINE_EXP)
    if not sens:
        st.caption("Run `python -m ghost.sensitivity` to add the robustness check.")
        return
    sm, rows = sens["summary"], pd.DataFrame(sens["settings"])
    n = sm["settings"]
    by = rows.groupby("bump_low").agg(lo=("succ_lo_B", "mean"), hi=("succ_hi_B", "mean"),
                                       sig=("fisher_p_conservative", lambda x: int((x < .05).sum())), k=("bump_low", "size"))
    metrics([
        ("", "B more frustrating than A", f'{sm["frust_b_higher"]}/{n}', "of rulebooks tested", "good"),
        ("", "A beats B, significant", f'{sm["significant_conservative"]}/{n}', "worst-case bound, Fisher p < 0.05", None),
        ("", "Rules that change nothing", "4 of 5", "only impatient escalation matters", None),
    ])
    if compact:
        return
    left, right = st.columns([1.1, 1], gap="large")
    with left:
        fig = go.Figure()
        xs = [f"+{int(b)} per obstacle" for b in by.index]
        fig.add_trace(go.Bar(x=xs, y=100 * by["lo"], name="B, worst case", marker_color=VARIANT_COLORS["B"],
                             hovertemplate="%{x}: B %{y:.0f}% (worst case)<extra></extra>"))
        fig.add_trace(go.Bar(x=xs, y=100 * by["hi"], name="B, best case", marker_color=VARIANT_COLORS["B"], opacity=.35,
                             hovertemplate="%{x}: B %{y:.0f}% (best case)<extra></extra>"))
        fig.add_hline(y=100, line=dict(color=VARIANT_COLORS["A"], width=2, dash="dot"),
                      annotation_text="A: 100% under every rulebook", annotation_position="top left")
        fig.update_layout(barmode="group", bargap=.45, barcornerradius=2)
        fig.update_yaxes(title="", ticksuffix="%", range=[0, 112]); fig.update_xaxes(title="Impatient personas' frustration per obstacle")
        st.caption("Success on B, averaged over the other rules")
        st.plotly_chart(style_fig(fig, 300), width="stretch", config={"displayModeBar": False})
    with right:
        st.markdown(
            f'<div class="repl"><b>What we did.</b> Frustration is computed from the obstacles each ghost logged, so every '
            f'recorded session was replayed under {n} alternative rulebooks (points per obstacle, the quit level, the '
            f'low-tech penalty, the cool-down), with no new AI calls. Replaying with today\'s rules reproduces every logged '
            f'outcome exactly.<br><br><b>What it shows.</b> A stays at 100%, and B converts worse and is more frustrating '
            f'under every rulebook. Whether the gap is statistically significant depends on one assumption only: that '
            f'<i>impatient</i> users escalate faster than others. At +2 or +3 '
            f'per obstacle, A beats B significantly in every setting; at +1, impatient ghosts stop rage-quitting and their '
            f'outcomes become unknown (the "best case" bar assumes they all would have finished).<br><br>'
            f'<b>Why +2 is defensible.</b> Shoppers abandon far more often on phones, where our impatient personas are '
            f'(<a href="https://contentsquare.com/blog/shopping-cart-abandonment-rate-statistics/" target="_blank">Contentsquare</a>), '
            f'and attention on the move comes in short bursts '
            f'(<a href="https://researchportal.helsinki.fi/en/publications/interaction-in-4-second-bursts-the-fragmented-nature-of-attention/" target="_blank">Oulasvirta et al., CHI 2005</a>). '
            f'The direction is supported by evidence; the exact size would need human calibration.</div>',
            unsafe_allow_html=True)


def evidence_html(p: dict) -> str:
    items = p.get("evidence") or []
    if not items:
        return ""
    lis = "".join(f'<li>{html.escape(e["claim"])} <a href="{e["url"]}" target="_blank">{html.escape(e["source"])}</a></li>'
                  for e in items)
    return f'<div class="rule"><b style="color:{TEXT}">Grounded in</b><ul style="margin:4px 0 0;padding-left:16px">{lis}</ul></div>'


# ===========================================================================
# PAGE: PERSONAS
# ===========================================================================

def page_personas():
    page_header("Personas", "Meet the ghosts",
                "Each persona's traits change how it behaves, and each trait is grounded in research on real shoppers.")
    rules = {
        "low": "Quits the moment frustration hits 5 · each obstacle +2 · 12-step budget",
        "medium": "Quits after two 5s in a row while still stuck · each obstacle +1 · 14-step budget",
        "high": "Never force-quits · each obstacle +1 · 15-step budget",
    }
    # One grid laid out in rows. Each card spans four rows of a shared subgrid, so the header, traits,
    # description and rules line up across every card in a row, whatever each text's length.
    cards = []
    for p in PERSONAS:
        tech = (" · guessing at unclear labels costs +1 extra" if p["tech_comfort"] == "low" else "")
        cards.append(
            f'<div class="pcard"><div class="row">{persona_avatar(p, 44)}<div><div class="who" '
            f'style="font-weight:600;color:{TEXT}">{html.escape(p["name"])}, {p["age"]}</div>'
            f'<div style="color:{MUTED};font-size:13px">{html.escape(p["description"])}</div></div></div>'
            f'<div class="traits">{persona_chips(p)}</div>'
            f'<div class="notes">{html.escape(p["behavior_notes"])}</div>'
            f'<div class="rule">{rules[p["patience"]]}{tech}</div></div>')
    st.markdown('<div class="pgrid">' + "".join(cards) + '</div>', unsafe_allow_html=True)
    section("", "Are these rules arbitrary?",
            "Every recorded session was replayed under 48 alternative rulebooks; the full analysis is in How it works")
    robustness_block(compact=True)
    with st.expander("The research behind each persona"):
        for p in PERSONAS:
            st.markdown(f'<div class="mini" style="margin-top:12px">{html.escape(p["name"])}</div>' + evidence_html(p),
                        unsafe_allow_html=True)


# ===========================================================================
# PAGE: OVERVIEW - the product story, top to bottom
# ===========================================================================
# Built like a product launch page (show the product working first, then the problem, the
# question, the method, the evidence, and why each choice was made), but every number on it
# comes from our own experiment files, and the academic reasoning is part of the story.

# Three runs of the same 30-session design. The headline is the one on the store people see today
# (photos, current styling), so its numbers match every replay. All three are reported on How it works.
HEADLINE_EXP = "exp-20261129-183057-current-store"   # current store
ORIGINAL_EXP = "exp-20261129-034056-main"            # first run, original store
REPLICATION_EXP = "exp-20261129-085419-redesign-v3"  # second run, restyled store before photos


@st.cache_data
def load_saved_report(exp_id: str) -> dict | None:
    path = config.RUNS_DIR / "experiments" / f"{exp_id}_report.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


@st.cache_data
def replay_html(stamp: float = 0.0) -> str | None:
    """The side-by-side replay, with every screenshot inlined so the iframe needs no file server."""
    demo_dir = config.ROOT / "assets" / "demo"
    if not (demo_dir / "demo.json").exists():
        return None
    demo = json.loads((demo_dir / "demo.json").read_text(encoding="utf-8"))
    demo["goal"] = GT["goal"]
    demo["icon"] = PERSONA_ICON.get(demo["persona"]["id"], "person")
    for lane in ("A", "B"):
        for s in demo[lane]["steps"]:
            b64 = base64.b64encode((demo_dir / s["img"]).read_bytes()).decode()
            s["img"] = f"data:image/jpeg;base64,{b64}"
    tpl = (config.ROOT / "ui" / "replay.html").read_text(encoding="utf-8")
    return tpl.replace("__DATA__", json.dumps(demo, ensure_ascii=False))


def chapter(num: str, kicker: str, title: str, lede: str = ""):
    st.markdown(f'<div class="chap"><h2>{title}</h2>'
                + (f'<p class="lede">{lede}</p>' if lede else "") + '</div>', unsafe_allow_html=True)


def page_overview():
    rep, rrep = load_saved_report(HEADLINE_EXP), load_saved_report(REPLICATION_EXP)

    # ---- Hero: the claim, then the product working --------------------------------------
    st.markdown(
        '<div class="hero2"><h1>Send in the ghosts</h1>'
        '<p>AI test users that walk through your site, think out loud and give up where your customers would. '
        'You get the funnel, the issues and an A/B test in minutes.</p>'
        '</div>',
        unsafe_allow_html=True)
    stamp = sum(f.stat().st_mtime for f in [config.ROOT / "ui" / "replay.html", config.ROOT / "assets" / "demo" / "demo.json"] if f.exists())
    page = replay_html(stamp)
    if page:
        components.html(page, height=545, scrolling=False)
        st.markdown('<div class="cap">A recorded race: one persona, the same goal, two versions of the store.</div>',
                    unsafe_allow_html=True)

    # ---- What it found: three numbers and one voice ------------------------------------------
    if rep:
        A, B = rep["ab"]["per_arm"]["A"], rep["ab"]["per_arm"]["B"]
        ab, fd = rep["ab"]["success_test"], rep.get("flaw_detection") or {}
        chapter("", "", "What the ghosts found",
                "Five personas tried a clean store and the same store with four planted flaws, 30 sessions in all.")
        st.markdown('<div class="stats">' + "".join(
            f'<div class="stat"><div class="v" style="color:{c}">{v}</div><div class="l">{l}</div></div>' for v, l, c in [
                (f'{100 * A["success_rate"]:.0f}%', "finished their order on the clean design", VARIANT_COLORS["A"]),
                (f'{100 * B["success_rate"]:.0f}%', "finished on the flawed design", VARIANT_COLORS["B"]),
                (f'{len(fd.get("detected", []))} of {len(fd.get("per_flaw", [])) or 4}', "planted flaws found in their own words", TEXT),
            ]) + '</div>', unsafe_allow_html=True)
        issues = rep.get("llm", {}).get("issues", {}).get("B", [])
        matches = {m["issue_index"]: m["flaw_id"] for m in rep.get("llm", {}).get("matches_B", [])}
        quote = next((iss["quotes"][0] for i, iss in enumerate(issues) if matches.get(i) == "F2" and iss.get("quotes")), None)
        if quote:
            st.markdown(f'<div class="quote" style="max-width:820px;margin-top:8px">“{html.escape(quote.replace(chr(34), ""))}”</div>'
                        f'<div class="cap">A ghost at the flawed cart, where “Continue” and “Proceed” look identical</div>',
                        unsafe_allow_html=True)
        st.page_link(PAGES["ab"], label="See the full results", icon=":material/arrow_forward:")

    # ---- How it works, in four words -----------------------------------------------------------
    chapter("", "", "How it works")
    loop = [
        ("Look", "A screenshot, plus every clickable thing numbered."),
        ("Think", "Claude picks one action as the persona and says why."),
        ("Act", "The browser does it. Obstacles raise frustration."),
        ("Learn", "Sessions become a funnel, issues and an A/B test."),
    ]
    st.markdown('<div class="loop4">' + "".join(
        f'<div class="lc"><div class="lt">{t}</div><div class="ld">{d}</div></div>' for t, d in loop) + '</div>',
        unsafe_allow_html=True)
    st.page_link(PAGES["how"], label="How it was built and tested", icon=":material/arrow_forward:")

    # ---- Try it ---------------------------------------------------------------------------------
    st.markdown('<div class="endcta"><div class="et">Try it yourself</div>'
                '<div class="ed">Pick a persona and race the two designs live.</div></div>', unsafe_allow_html=True)
    st.page_link(PAGES["live"], label="Run a ghost live", icon=":material/play_arrow:")


# ===========================================================================
# PAGE: HOW IT WORKS (the method, for someone evaluating the product)
# ===========================================================================

def table(headers: list[str], rows: list[list[str]]) -> str:
    """Small HTML table in the dashboard style. Cells may contain trusted inline HTML."""
    head = "".join(f"<th>{h}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="tbl"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


STORY_SVG = '''<svg viewBox="0 0 840 86" width="100%" style="max-width:840px" xmlns="http://www.w3.org/2000/svg" font-family="Archivo, Arial, sans-serif">
  <defs><marker id="sa" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
    <path d="M0 0 L10 5 L0 10 z" fill="#3a3a3a"/></marker>
    <marker id="so" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
    <path d="M0 0 L10 5 L0 10 z" fill="#5b2bff"/></marker></defs>
  <g fill="none" stroke="#3a3a3a" stroke-width="1.2" marker-end="url(#sa)"><line x1="141" y1="24" x2="189" y2="24"/><line x1="394" y1="24" x2="442" y2="24"/><line x1="630" y1="24" x2="678" y2="24"/></g>
  <g font-size="17" font-weight="650" fill="#0a0a0a"><text x="0" y="30">A persona</text><text x="209" y="30">A ghost in a browser</text><text x="462" y="30">A log of every step</text><text x="698" y="30">The findings</text></g>
  <g font-size="13" fill="#767676"><text x="0" y="56">age, device, patience</text><text x="209" y="56">looks, thinks, acts</text><text x="462" y="56">screenshots, thoughts</text><text x="698" y="56">funnel, issues, A/B test</text></g>
  <text x="209" y="78" font-size="13" fill="#5b2bff">repeats until done or fed up</text>
</svg>'''


def runs_table():
    """All three runs of the experiment side by side, read from their saved reports."""
    rows = []
    for exp, store in ((ORIGINAL_EXP, "Original store"), (REPLICATION_EXP, "Restyled store"), (HEADLINE_EXP, "Current store (headline)")):
        r = load_saved_report(exp)
        if not r or "ab" not in r:
            continue
        t = r["ab"]["success_test"]
        fd = r.get("flaw_detection") or {}
        rows.append([store, f'{100 * t["p_a"]:.0f}%', f'{100 * t["p_b"]:.0f}%', f'{t["fisher_p"]:.3f}',
                     f'{len(fd.get("detected", []))} of {len(fd.get("per_flaw", [])) or 4}'])
    if rows:
        st.markdown(table(["Run", "Completed on A", "Completed on B", "Fisher p", "Flaws found"], rows), unsafe_allow_html=True)


def page_how():
    # Draft wording, written in the first person: replace the first two sections with your own reasons.
    st.markdown('''<style>
      .story { max-width: 760px; }
      .story h3 { font-size: 21px !important; font-weight: 650 !important; margin: 44px 0 8px !important; padding: 0 !important; }
      .story p { font-size: 16px; line-height: 1.7; color: var(--ink-2); margin: 0 0 12px; }
      .story p b { color: var(--ink); font-weight: 600; }
      .eq { font-family: 'IBM Plex Mono', monospace; font-size: 13px; line-height: 1.9; background: var(--paper-2);
            padding: 12px 16px; color: var(--ink); }
      .eq .c { color: var(--ink-3); }
      .msec { margin: 34px 0 10px; }
      .msec h3 { font-size: 19px !important; font-weight: 650 !important; margin: 0 0 6px !important; padding: 0 !important; }
      .msec p { color: var(--ink-2); font-size: 15px; line-height: 1.65; max-width: 820px; margin: 0; }
      .tbl td:first-child { font-weight: 600; }
      .diagram { padding: 8px 0; background: transparent; }
    </style>''', unsafe_allow_html=True)

    page_header("", "How it works", "Why I built Ghost Users, how the pieces fit together, and how I tested whether it works. An MSBA Digital Product Management project.")

    def para(title: str, *paragraphs: str):
        st.markdown('<div class="story"><h3>' + title + '</h3>' + "".join(f"<p>{t}</p>" for t in paragraphs) + "</div>",
                    unsafe_allow_html=True)

    para("The problem",
         "Most product decisions about a design get checked after launch, by watching conversion numbers. By then "
         "the friction has already cost customers. Usability testing catches it earlier, but each round means "
         "recruiting people, scheduling sessions and analyzing recordings, so small design changes usually ship "
         "without one.",
         "Nielsen's classic advice is to test with about five people per round, and to measure whether one design "
         "beats another you need twenty or more per group. That is the gap I wanted to look at.")
    para("Why this project",
         "It sits where this program meets: product thinking (funnels, A/B tests, what makes users quit), analytics "
         "(experiment design and statistics) and a new technology, AI agents that can use a real website. The "
         "question I set out to answer: <b>can AI personas act as a cheap first round of usability testing, good "
         "enough to tell a flawed design from a clean one and explain why?</b>")
    para("The idea",
         "Give an AI model a persona (an age, a device, how patient and how comfortable with technology it is), a goal "
         "on a real website, and control of a real browser. Let it try, record everything it sees, does and thinks, "
         "and turn many of those sessions into the evidence a product team would want.")

    st.markdown('<div class="story"><h3>How the pieces fit together</h3></div>', unsafe_allow_html=True)
    st.markdown('<div class="diagram">' + STORY_SVG + '</div>', unsafe_allow_html=True)
    para("",
         "<b>A persona.</b> Each of the five ghosts has traits that change its behavior in code, not just in how it "
         "talks: an impatient ghost gets fewer steps and quits sooner; a ghost who isn't confident with technology "
         "gets more frustrated by unclear labels. The traits are grounded in published research on real shoppers.",
         "<b>A ghost in a browser.</b> A real Chrome window opens the site. At every step the ghost gets a screenshot "
         "and a numbered list of what's clickable, Claude decides one action as the persona and explains why, and the "
         "browser does it. Code tracks frustration from the obstacles the ghost reports and stops it if it gives up.",
         "<b>A log of every step.</b> Every screenshot, action, thought and frustration level is saved, so any "
         "session can be replayed and re-analyzed later without running it again.",
         "<b>The findings.</b> The logs become a funnel (where sessions dropped off), a ranked list of usability "
         "issues with the ghosts' own quotes, and an A/B comparison with proper statistics.")

    para("How I tested whether it works",
         "I needed a case where the right answer was known in advance. So I built a small food-ordering store twice: "
         "a clean version, and a version with four usability flaws planted on purpose and written down beforehand. "
         "Five personas each tried both versions three times, 30 sessions in total, and success was checked from the "
         "actual order placed, not from what the ghost claimed.",
         "The result, on the store as it looks today: every ghost finished the clean store and 47% finished the "
         "flawed one, a difference unlikely to be chance (Fisher's exact p = 0.002). The ghosts surfaced three of the four planted flaws in their own "
         "words, without seeing the answer key. I ran the same experiment three times as the store's look changed, "
         "and all three point the same way. Replaying every session under 48 alternative frustration rules, the "
         "flawed store converted worse and was more frustrating in all of them.")
    runs_table()
    para("What it can and can't do",
         "It's a fast, cheap first filter: about $0.05 and 30 seconds per session. It is not a replacement for "
         "people. The ghosts read more carefully than humans: they filled in every form field, so the one flaw that "
         "relied on people skipping a field was never found. The frustration scores are a documented model, not "
         "measured emotion, and they haven't been calibrated against real users yet. That's the next step.")

    with st.expander("Technical details: the full method"):
        how_technical()


def how_technical():
    """The full method, shown collapsed under the story on How it works."""
    # A quieter variant of the house style for this page only: hairline rules instead of black bars,
    # sentence-case section titles, light table headers. It reads like a methods section, not a launch page.




    def msec(no: str, title: str, text: str = ""):
        st.markdown(f'<div class="msec"><h3>{title}</h3>'
                    + (f"<p>{text}</p>" if text else "") + "</div>", unsafe_allow_html=True)

    # §3 ------------------------------------------------------------------------------------
    msec("3", "One step of the loop",
         "The model never gets pixel coordinates or raw HTML. It gets a screenshot plus a numbered list of what is "
         "visible on screen (a “set-of-marks” observation), and must answer with exactly one tool call whose fields "
         "are enforced by the API schema.")
    c1, c2 = st.columns(2, gap="medium")
    with c1:
        st.caption("Input (abridged)")
        st.code('Persona: Margaret, 68 · low tech comfort · high patience\n'
                'Goal: Order one burrito and check out for under $15.\n'
                'History: added a burrito; now on the cart page.\n\n'
                'Visible elements:\n'
                '  [3]  link   "Menu"\n'
                '  [9]  button "Continue"\n'
                '  [10] button "Proceed"\n'
                '  (2 more below - scroll to see them)', language=None)
    with c2:
        st.caption("Output: one tool call")
        st.code('click(\n'
                '  element_id  = 10,\n'
                '  thought     = "Continue might mean keep shopping.\n'
                '                 I\'ll guess Proceed is checkout.",\n'
                '  obstacle    = "unclear_label",\n'
                '  frustration = 3,\n'
                ')', language="python")

    # §4 ------------------------------------------------------------------------------------
    msec("4", "Persona model",
         "Asked to rate its own frustration, the model stayed near 2 out of 5 regardless of what happened. So "
         "perception and personality are separated: the model reports the obstacle it hit, and a fixed rule turns "
         "obstacles into frustration using the persona's traits.")
    left, right = st.columns([1, 1.2], gap="large")
    with left:
        st.markdown('<div class="eq">'
                    'f₀ = 1<br>'
                    'obstacle at step t:&nbsp; f ← min(5, f + Δ)<br>'
                    '<span class="c">&nbsp;&nbsp;Δ = 2 if patience is low, else 1</span><br>'
                    '<span class="c">&nbsp;&nbsp;+1 if tech comfort is low and the label was unclear</span><br>'
                    'two calm steps in a row:&nbsp; f ← max(1, f − 1)<br>'
                    'rage quit:&nbsp; f = 5 while still stuck<br>'
                    '<span class="c">&nbsp;&nbsp;low patience: once · medium: twice in a row · high: never</span>'
                    '</div>', unsafe_allow_html=True)
        st.write("")
        st.markdown(table(["Trait", "What it changes"], [
            ["Patience", "Step budget (12 / 14 / 15), frustration per obstacle, when the agent quits"],
            ["Tech comfort", "Extra frustration on unclear labels; told to read literally and avoid unlabeled icons"],
            ["Device", "Real viewport and touch emulation (iPhone 13 for mobile personas)"],
        ]), unsafe_allow_html=True)
    with right:
        demo_path = config.ROOT / "assets" / "demo" / "demo.json"
        if demo_path.exists():
            demo = json.loads(demo_path.read_text(encoding="utf-8"))
            fig = go.Figure()
            for v, color in (("A", "#b5b5b0"), ("B", TEXT)):
                st_ = demo[v]["steps"]
                fig.add_trace(go.Scatter(x=[s["step"] for s in st_], y=[s["frustration"] for s in st_],
                                         mode="lines+markers", name=f"Variant {v}", line=dict(color=color, width=2, shape="hv"),
                                         marker=dict(size=7, color=color), hovertemplate="Step %{x}: %{y}/5<extra></extra>"))
            hits = [s for s in demo["B"]["steps"] if s.get("flaw")]
            fig.add_trace(go.Scatter(x=[s["step"] for s in hits], y=[s["frustration"] for s in hits], mode="markers+text",
                                     text=[s["flaw"] for s in hits], textposition="top center",
                                     textfont=dict(color=ACCENT, size=11, family="IBM Plex Mono"),
                                     marker=dict(size=11, color=ACCENT, line=dict(color="#fff", width=2)),
                                     name="Planted flaw hit", hovertemplate="Step %{x}: %{text}<extra></extra>"))
            style_fig(fig, 290)
            fig.update_layout(yaxis=dict(range=[0.5, 5.8], dtick=1, title="Frustration"), xaxis=dict(dtick=1, title="Step"))
            st.caption(f'The model in action: {demo["persona"]["name"]} (high patience, low tech comfort) on both designs.')
            st.plotly_chart(fig, width="stretch", config={"displayModeBar": False})
    st.markdown('<div class="mini">Sensitivity analysis: are the thresholds arbitrary?</div>', unsafe_allow_html=True)
    robustness_block()

    # §5 ------------------------------------------------------------------------------------
    msec("5", "Experimental design",
         "A within-persona A/B test on a purpose-built store with a known answer key. Both variants share the same "
         "menu, prices and cart code; only the interface differs, so differences in outcome can be attributed to the UX.")
    st.markdown(table(["", "Setting"], [
        ["Task", html.escape(GT["goal"])],
        ["Control (A)", "Clean design: labeled cart, “View cart” after adding, one Checkout button, 4-field form"],
        ["Treatment (B)", "Same store with four planted flaws, written down before any session was run (table below)"],
        ["Sample", "5 personas × 2 variants × 3 repetitions = 30 sessions, 15 per arm"],
        ["Assignment", "Every persona sees both variants; sessions run in a seeded, shuffled, interleaved order"],
        ["Outcome check", "Read from the placed order: confirmation page, exactly one burrito, total under $15"],
    ]).replace("<th></th>", "<th>Element</th>"), unsafe_allow_html=True)
    st.write("")
    st.markdown(table(["Flaw", "Planted in B", "Page"], [
        [f["id"], html.escape(f["name"]), html.escape(f["page"])] for f in GT["flaws"]]), unsafe_allow_html=True)

    # §6 ------------------------------------------------------------------------------------
    msec("6", "Measures")
    st.markdown(table(["Measure", "Operationalization", "Role"], [
        ["Task success", "Verified order matching the goal (not the agent's claim)", "Primary outcome"],
        ["Funnel reach", "Share of sessions reaching each page", "Locates the drop-off"],
        ["Steps to complete", "Actions taken, successful sessions only", "Effort"],
        ["Frustration", "Rule-based score, 1–5 (§4); average and peak per session", "Experience quality"],
        ["Usability score", "0.5 · success + 0.3 · calm + 0.2 · efficiency, 0–100", "Single summary"],
        ["Flaw detection rate", "Planted flaws matched by ≥ 1 blindly extracted issue, ÷ 4", "Validity of the tool"],
    ]), unsafe_allow_html=True)

    # §7 ------------------------------------------------------------------------------------
    msec("7", "Analysis")
    st.markdown(table(["Test", "Question", "Why this one"], [
        ["Two-proportion z-test", "Do success rates differ?", "Standard A/B test on a binary outcome"],
        ["Fisher's exact test", "Same question, exact", "Reliable at 15 per arm, where the z-test's approximation is shaky"],
        ["95% Wald interval", "How large is the gap?", "Effect size, not just significance (approximate at small N)"],
        ["Welch's t-test", "Do steps and frustration differ?", "No equal-variance assumption"],
        ["χ² sample-ratio check", "Did each arm get its planned sessions?", "Catches broken randomization (α = 0.01)"],
        ["Blind issue extraction", "What went wrong, in words?", "A separate model call never sees the answer key; a second call maps its issues to flaws"],
    ]), unsafe_allow_html=True)

    # §8 ------------------------------------------------------------------------------------
    msec("8", "Validity and limitations")
    st.markdown(table(["Threat", "What we did", "What remains"], [
        ["Internal", "Identical code and content across variants; interleaved order; verified outcomes",
         "One test site, built by us"],
        ["Construct", "Frustration is a documented rule, not self-report; traits grounded in published shopper research; "
         "results replayed under 48 alternative rulebooks", "The rule's weights are not calibrated on people; the success "
         "gap depends on impatient users escalating faster"],
        ["External", "Personas differ in device, patience and tech comfort",
         "LLM agents read more carefully than people; F3 (unmarked field) was never triggered"],
        ["Statistical", "Exact test, effect sizes, sample-ratio check, a full replication",
         "Success on B varied between runs (60%, 73%, 47%); steps and frustration were stable"],
    ]), unsafe_allow_html=True)

    # §9 ------------------------------------------------------------------------------------
    msec("9", "Implementation")
    st.markdown(table(["Component", "Tool"], [
        ["Browser automation", "Playwright · Chromium (desktop and iPhone 13 emulation)"],
        ["Agent reasoning", "Anthropic API · Claude Sonnet 5.5 · strict tool calling"],
        ["Data", "One JSON log per session plus screenshots; one manifest per experiment"],
        ["Analysis", "pandas · SciPy · a separate Claude call for issue extraction"],
        ["Interface", "Streamlit · Plotly"],
    ]), unsafe_allow_html=True)
    st.markdown('<div class="refs">Sources: J. Nielsen, “Why You Only Need to Test with 5 Users,” NN/g, 2000; '
                'NN/g, “How Many Test Users in a Usability Study?” 2012.</div>', unsafe_allow_html=True)


# ===========================================================================
# Shell: sidebar + navigation
# ===========================================================================

# Brand mark (line-drawn ghost) above the sidebar nav.
st.logo(str(config.ROOT / "assets" / "logo.svg"), size="large", icon_image=str(config.ROOT / "assets" / "icon.svg"))

PAGES = {
    "overview": st.Page(page_overview, title="Overview", icon=":material/home:", url_path="overview", default=True),
    "how": st.Page(page_how, title="How it works", icon=":material/schema:", url_path="how-it-works"),
    "live": st.Page(page_live, title="Live run", icon=":material/play_circle:", url_path="live"),
    "ab": st.Page(page_ab, title="A/B experiment", icon=":material/science:", url_path="ab"),
    "report": st.Page(page_report, title="Report", icon=":material/monitoring:", url_path="report"),
    "personas": st.Page(page_personas, title="Personas", icon=":material/group:", url_path="personas"),
}
nav = st.navigation({
    "Story": [PAGES["overview"], PAGES["how"]],
    "Product": [PAGES["live"], PAGES["ab"], PAGES["report"]],
    "Setup": [PAGES["personas"]],
})

with st.sidebar:
    st.write("")
    key_ok = bool(os.getenv("ANTHROPIC_API_KEY"))
    dot = lambda ok: f'<span class="dot" style="background:{"#0ca30c" if ok else "#d03b3b"}"></span>'
    if ONLINE:
        live = "unlocked" if st.session_state.get("unlocked") else "passcode needed"
        st.markdown(f'<div class="sb-status">{dot(bool(st.session_state.get("unlocked")))}Live runs · {live}<br>'
                    f'<span style="color:{MUTED}">{ms("memory", 14)} {config.MODEL}</span></div>',
                    unsafe_allow_html=True)
    a_up, b_up = port_in_use(8001), port_in_use(8002)
    if not ONLINE:
        st.markdown(
            f'<div class="sb-status">{dot(a_up)}Variant A · :8001<br>{dot(b_up)}Variant B · :8002<br>'
            f'{dot(key_ok)}API key {"connected" if key_ok else "missing"}<br>'
            f'<span style="color:{MUTED}">{ms("memory", 14)} {config.MODEL}</span></div>',
            unsafe_allow_html=True)

nav.run()
