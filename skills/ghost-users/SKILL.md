---
name: ghost-users
description: Usability-test and A/B-compare two versions of a website with AI personas ("ghosts") that use it in a real browser, think out loud and give up where real customers would. Use when someone wants to know which of two designs, pages or flows works better, wants a quick usability test of a site or staging build, or asks to "send in the ghosts".
argument-hint: "[url-a] [url-b] [goal]"
---

# Ghost Users

Five research-grounded personas (an impatient student on a phone, a 68-year-old first-time buyer, a price comparer, a distracted parent, a power user) each try the same goal on version A and version B of a site in a real Chromium browser. Every step is logged with a screenshot and the persona's reasoning. The result is a success rate per version, a significance test, steps and frustration, who gave up, and the usability issues in the ghosts' own words.

The tool is already written; do not re-implement it. Run the scripts below.

- Tool folder: `${CLAUDE_PLUGIN_ROOT}`
- Data folder (environment, results, API key): `${CLAUDE_PLUGIN_DATA}`

If the two paths above still read literally as `${...}`, this skill was copied in on its own rather than installed as a plugin. Then use `~/.ghost-users` as the tool folder (create it with `git clone https://github.com/yashasvarma14/ghost-users ~/.ghost-users` if it does not exist, `git -C ~/.ghost-users pull` if it does) and `~/.ghost-users-data` as the data folder, and substitute those paths in every command below.

## 1. One-time setup (skip if `${CLAUDE_PLUGIN_DATA}/venv` exists)

```bash
python -m venv "${CLAUDE_PLUGIN_DATA}/venv"
PY="${CLAUDE_PLUGIN_DATA}/venv/bin/python"; [ -x "$PY" ] || PY="${CLAUDE_PLUGIN_DATA}/venv/Scripts/python.exe"
"$PY" -m pip install -q -r "${CLAUDE_PLUGIN_ROOT}/requirements.txt"
"$PY" -m playwright install chromium
```

The ghosts call the Anthropic API, so an `ANTHROPIC_API_KEY` must be available, either in the environment or as a line `ANTHROPIC_API_KEY=...` in `${CLAUDE_PLUGIN_DATA}/.env`. If neither exists, tell the user where to put it and stop. Never ask them to paste the key into the conversation, and never print it.

## 2. Agree on the test before spending anything

Collect, asking only for what is missing:

- **Version A and version B URLs.** The start page of each (for example production vs staging, or two branches deployed side by side). Only test sites the user owns or is allowed to test. Ghosts stay on each start URL's host:port and type only obvious fake data ("Test User", the 4242 test card), but never point them at a live checkout that charges real money.
- **The goal**, one sentence a customer would have, for example "Find a plan under $20 a month and start the free trial".
- **Size.** Quick look: `--n 1` (5 personas × 2 versions = 10 sessions). A result worth deciding on: `--n 3` (30 sessions). More sessions make the significance test meaningful; 10 sessions show direction, not proof.

State the cost before running: about $0.05 and 30 seconds per session, so about $0.50 for a quick look and $1.50 for 30 sessions. Wait for a yes.

## 3. Run it

```bash
PY="${CLAUDE_PLUGIN_DATA}/venv/bin/python"; [ -x "$PY" ] || PY="${CLAUDE_PLUGIN_DATA}/venv/Scripts/python.exe"
GHOST_DATA_DIR="${CLAUDE_PLUGIN_DATA}" "$PY" "${CLAUDE_PLUGIN_ROOT}/scripts/run_experiment.py" \
  --url-a "<URL A>" --url-b "<URL B>" --goal "<goal>" --n 1 --yes --analyze --name "<short-label>"
```

Run it in the background when it is 10 or more sessions, and tell the user it is running. Optional flags: `--personas jordan margaret` (ids: jordan, margaret, priya, dave, alex), `--parallel 2` (faster, slightly flakier).

To show how the tool works without the user's own site, leave out `--url-a`, `--url-b` and `--goal`: it then runs the bundled CampusEats store, a clean version against one with four planted usability flaws.

## 4. Report back

Read the printed report (also saved as `<experiment>_report.json` in `${CLAUDE_PLUGIN_DATA}/runs/experiments/`) and answer in this order:

1. **The verdict in one sentence**: which version did better, by how much, and how sure (Fisher's exact p; with fewer than about 15 sessions per version, say the result shows direction only).
2. **A small table**: success rate, average steps on successful sessions, average frustration (1 to 5) and how many gave up, for A and B.
3. **Who struggled**: the personas that failed or were most frustrated on the weaker version.
4. **The top issues**, each with one short quote from a ghost.
5. **Caveats**, briefly: on the user's own sites success is what the ghost reported (orders are only verified on the bundled store); ghosts read more carefully than people, so traps that rely on carelessness can be missed; this is a first filter before testing with real users.

Offer the visual dashboard for replaying sessions step by step:

```bash
GHOST_DATA_DIR="${CLAUDE_PLUGIN_DATA}" "${CLAUDE_PLUGIN_DATA}/venv/bin/streamlit" run "${CLAUDE_PLUGIN_ROOT}/app.py"
```

(On Windows the program is `${CLAUDE_PLUGIN_DATA}/venv/Scripts/streamlit.exe`.) The A/B experiment and Report pages list the new experiment. A public demo with recorded results is at https://ghost-users.streamlit.app.
