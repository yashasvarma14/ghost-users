# Ghost Users

**Agentic-AI usability testing.** AI personas ("ghosts") open a real website in a real browser, try to complete a goal, and think out loud while they do it. The app reports where they struggled, shows a conversion funnel, and runs a proper A/B comparison between two versions of a page.

MSBA Digital Product Management final project.

---

## Quick start

**Requirements:** Python 3.11+ and an Anthropic API key.

```powershell
# 1. Install (one time, about 2 minutes)
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium

# 2. Add your API key
copy .env.example .env
notepad .env          # paste your key after ANTHROPIC_API_KEY=
```

On Mac/Linux use `python3 -m venv .venv`, `.venv/bin/python` instead of `.venv\Scripts\python`, `cp` instead of `copy`, and any text editor.

### The single command: run the full experiment

```powershell
.venv\Scripts\python run_experiment.py --analyze
```

This runs **5 personas × 2 variants × 3 repetitions = 30 sessions** against the local CampusEats test site, then prints the full analysis (A/B stats, funnel, issues, flaw detection). It starts the test site by itself, prints a cost/time estimate first (about **$1.50 and 13 minutes**) and asks before spending anything. Add `--yes` to skip the question.

### The dashboard

```powershell
.venv\Scripts\streamlit run app.py
```

Opens http://localhost:8501. The sidebar runs **Story** (Overview, How it works), **Product** (Live run, A/B experiment, Report) and **Setup** (Personas). The style is white paper, black ink and one ultraviolet accent (`#5b2bff`) that always marks Variant B or a planted flaw, set in Archivo. All styling lives in `ui/swiss.css`:

| Page | What it does |
|---|---|
| **Overview** | The product in one screen: the headline, a side-by-side replay of Margaret on both designs (a real recorded race on the current store, plays without the API), three numbers from the headline experiment with a ghost's own words, a four-step summary of how it works, and a link to try it live. Rebuild the replay with `python scripts/build_demo.py`. |
| **How it works** | Why the project exists and how the pieces fit: the problem, the idea, a diagram of persona → ghost in a browser → log → findings, how it was tested (all three runs side by side) and what it can and can't do. The full technical method (prompting, frustration model, statistics, validity) is folded underneath. |
| **Live run** | A guided head-to-head race: pick a persona, see what A and B are (and which flaws to watch for in B), then one click runs the same ghost on both designs at once. Each lane narrates look → think → act, shows the ghost's thought, tracks frustration, and flags planted flaws as they're hit. The race runs in the background, so clicking around or switching pages doesn't stop it. It ends with a verdict, an A-vs-B recap, and a step-by-step replay of both runs. About $0.10 per race. |
| **A/B experiment** | Opens on the headline experiment: success for A and B, a one-line verdict, success by persona, and which planted flaws the ghosts found. The z-test, Fisher's exact test, 95% CI, Welch t-tests and sample-ratio check are under "Statistics in detail". Can also start a new experiment. |
| **Report** | Opens on the headline experiment (or this session's live races): three findings computed from the data, where sessions drop off, a session player (click any step, ← →, or Play) and ranked issues with quotes. Frustration over time, every journey and the raw data are folded away. |
| **Personas** | The five ghosts, the research behind each trait, how each trait changes their behavior, and how robust the result is to the frustration rules. |

---

## All commands

| Command | What it does | Cost |
|---|---|---|
| `python serve_site.py` | Serves the test site: Variant A on :8001, Variant B on :8002 (every other command starts it automatically) | free |
| `python tests/smoke_site.py` | Scripted (non-AI) check that both variants work and all 4 flaws exist | free |
| `python run_one.py --persona margaret --variant B` | One ghost, one site, printed step by step. `--headed` shows the browser; `--url ... --goal ...` tests any site | ~$0.05 |
| `python run_one.py --persona alex --variant A --mock` | Same, with a rule-based stand-in brain (tests the plumbing, no API key needed) | free |
| `python run_experiment.py` | Full experiment. Options: `--n 5`, `--personas jordan dave`, `--variants A`, `--parallel 3`, `--yes`, `--analyze`, `--mock` | ~$0.05/run |
| `python analyze.py` | Analyze the latest experiment (or `--experiment <id>`). LLM results are cached; `--refresh` redoes them, `--no-llm` skips them | ~$0.05 once |
| `streamlit run app.py` | Dashboard | per run |

(Prefix each with `.venv\Scripts\` on Windows, e.g. `.venv\Scripts\python run_one.py ...`.)

Settings live in `.env` / `config.py`: `GHOST_MODEL` (default `claude-sonnet-5-5`), `GHOST_EFFORT` (default `low`), `GHOST_MAX_STEPS` (15), `GHOST_RUN_TIMEOUT_S` (60), `GHOST_FALLBACKS` (1).

---

## How it works

### The agent loop (`ghost/agent.py`)

Every step:

1. **Observe** (`ghost/observer.py`). Take a screenshot of the visible screen, and tag every visible button, link, input and select with a numbered `data-ghost-id`. The model gets a list like `[7] button "Add to cart"`. Clicking by number is much more reliable than asking an LLM for pixel coordinates. Only elements **on screen** are listed, plus a note like "4 more below, scroll to see them", so a ghost can't "see" a footer link a real person would have to scroll to. Unlabeled elements show as `(no text)`, which is exactly how an unlabeled icon looks to a screen reader.
2. **Decide** (`ghost/brain.py`). One Claude call with the persona, goal, a short text history, the element list and the screenshot. The model must call exactly one tool: `click`, `type`, `fill_form`, `select`, `scroll`, `go_back`, `finish`, or `give_up`. Every tool also requires a first-person in-character `thought`, a `frustration` self-rating, and the `obstacle` it just hit. `strict: true` makes the API guarantee those fields.
3. **Act** with Playwright. Failures are fed back the way a person would experience them ("tried to click it but nothing happened, something seems to be covering it"), not as Playwright errors.
4. **Log** the step number, URL, page, action, thought, frustration, obstacle, screenshot path and timestamp to `runs/<run_id>/run.json`, plus one PNG per step.

**Guardrails:** max 15 steps; 60s per run; the browser itself aborts any navigation to a different host:port; anything typed that looks like a real card number gets swapped for the `4242 4242 4242 4242` test card; ghosts are told to use only obviously fake data ("Test User", `test.user@example.com`).

### Personas (`personas.json`, editable)

| Persona | Age | Device | Tech | Patience |
|---|---|---|---|---|
| Jordan, college student between classes | 20 | mobile | high | low |
| Margaret, first-time online orderer | 68 | desktop | low | high |
| Priya, budget-conscious price comparer | 26 | desktop | medium | medium |
| Dave, distracted parent | 41 | mobile | medium | low |
| Alex, power user | 29 | desktop | high | medium |

Mobile personas use Playwright's iPhone 13 emulation (real viewport, user agent, touch).

**Traits change behavior in code, not just in the prompt:**

| Trait | Effect |
|---|---|
| Patience → step budget | low 12, medium 14, high 15 steps |
| Patience → frustration per obstacle | low +2, medium/high +1 |
| Patience → rage quit | low quits the moment frustration hits 5; medium after two 5s in a row; high never force-quits. A step only counts toward a rage quit if the ghost is still stuck on it (it reported an obstacle). |
| Low tech comfort | +1 extra frustration when guessing at unclear labels or hunting for things; prompted to read literally and avoid unlabeled icons |
| Device | viewport, touch emulation, prompt context |

### Test site with ground truth (`site/`, `ground_truth.json`)

**CampusEats** is a small campus food store (menu → item → cart → checkout → confirmation). Both variants share the same menu, prices, cart logic and food photos (`site/shared/`; photos from Unsplash, credited in `site/shared/img/CREDITS.md`); only the UI differs, so any A/B difference comes from the UX. The first two runs in the results below ran before the photos were added; the headline run uses them.

- **Variant A (clean):** labeled cart in the header with a count, a "View cart →" link after adding, one clear "Checkout →" button, a 4-field checkout with inline errors.
- **Variant B (flawed)** has 4 planted flaws:
  1. **F1:** the cart is only a small, unlabeled, faded icon in the footer, and "Added." disappears after 2s with no link.
  2. **F2:** identical "Continue" (actually *back to menu*) and "Proceed" (checkout) buttons.
  3. **F3:** a 9-field checkout where Phone is required but has no asterisk, with a vague error that doesn't name the field.
  4. **F4:** a promo popup that covers the "Place order" button, closable only by a tiny low-contrast ×.

**Goal for both:** "Order one burrito and check out for under $15." A regular burrito totals $11.26 and a large $13.97; two burritos go over. The decoy "Burrito Bowl" doesn't count.

### Analysis (`ghost/analysis.py`, `analyze.py`)

- **Verified success.** The ghost saying "done" isn't trusted. On CampusEats the placed order is read from the page and checked against the goal (confirmation page, exactly one burrito, under $15). Claim vs reality mismatches are reported.
- **Funnel:** % of sessions reaching each page.
- **Friction detection:** one LLM call per variant reads every thought and returns de-duplicated issues with severity, pages, run IDs and quotes. **This call never sees `ground_truth.json`.** A second, separate call maps each issue to a planted flaw (or "NONE"). **Flaw detection rate** = planted flaws matched by ≥1 issue / 4, plus the % of B sessions that surfaced each flaw.
- **A/B stats:** success rate per variant, two-proportion z-test (pooled SE), 95% Wald CI on the difference, Fisher's exact test (valid at small N), Welch t-tests on steps (successful sessions only) and frustration, and a **sample-ratio check** (chi-square of observed vs planned runs per arm, α = 0.01).
- **Usability score (0-100)** = 50% success rate + 30% calm (1 − (avg frustration − 1)/4) + 20% efficiency (best path ÷ average successful path, same yardstick for both variants).


### Are the frustration rules arbitrary? (`ghost/sensitivity.py`)

Frustration is computed from the obstacles each ghost logged, so every recorded session can be replayed under different rules with no new API calls: `python -m ghost.sensitivity` (headline) or `python -m ghost.sensitivity <experiment_id>`. It tests 48 rulebooks: points per obstacle for impatient personas (+1/+2/+3) and for everyone else (+1/+2), the low-tech penalty (0/+1), the quit level (4/5) and the cool-down (2/3 calm steps). If new rules would make a ghost quit earlier, that session becomes a failure. If a ghost originally rage-quit but the new rules wouldn't make it quit, its outcome is unknown, so success is reported as a worst-case and a best-case bound. Sanity check: replaying with today's rules reproduces every logged outcome exactly.

**Results (first run; the headline run is even stronger: B worse under all 48 rulebooks):**
- A stays at 100% and **B is more frustrating than A under all 48 rulebooks**.
- **Four of the five rules change nothing.** The success gap depends on one assumption only: that impatient users escalate faster.
  - At +2 or +3 per obstacle, A beats B significantly in every setting (32/48 overall).
  - At +1, Jordan and Dave stop rage-quitting and their outcomes become unknown.
- The replication behaves the same way: B is worse in 44/48 settings, and B is more frustrating in 48/48.

**Why +2 for impatient personas is defensible:**
- Shoppers abandon carts considerably more often on phones than on desktop, roughly 7–15 points higher across datasets ([Contentsquare](https://contentsquare.com/blog/shopping-cart-abandonment-rate-statistics/)).
- Attention on the move comes in short bursts ([Oulasvirta et al., CHI 2005](https://researchportal.helsinki.fi/en/publications/interaction-in-4-second-bursts-the-fragmented-nature-of-attention/)).

The evidence supports the direction; the exact size would need calibration against human sessions.

### Personas grounded in research (`personas.json` → `evidence`)

Each persona's traits cite published research on how real shoppers behave:
- **Mobile abandonment and fragmented attention:** Jordan and Dave.
- **Older adults' device confidence** ([Pew Research](https://www.pewresearch.org/internet/2017/05/17/barriers-to-adoption-and-attitudes-towards-technology/), 2015 survey data): Margaret.
- **Extra costs as the top checkout-abandonment reason** ([Baymard](https://baymard.com/blog/cart-abandonment-rate)): Priya.
- **Jakob's Law** ([NN/g](https://www.nngroup.com/videos/jakobs-law-internet-ux/)): Alex.

The sources appear on the Personas page, and the robustness check appears on the Personas page and in the technical details on How it works.

---

## Results

The same 30-session experiment (5 personas × 2 designs × 3 runs) was run three times as CampusEats' look changed. The flaws, prices and page flow were identical every time.

| Run | Store version | Completed on A | Completed on B | Fisher's exact p | Flaws found |
|---|---|---|---|---|---|
| **Headline** `exp-20261129-183057-current-store` | current (restyled, food photos) | **100%** | **47%** | **0.002** | 3 of 4 |
| First run `exp-20261129-034056-main` | original | 100% | 60% | 0.017 | 3 of 4 |
| Second run `exp-20261129-085419-redesign-v3` | restyled, before photos | 100% | 73% | 0.10 | 3 of 4 |

**Why the headline is the current-store run:** it's the store people see in the dashboard, so its numbers match every session replay. All three runs point the same way; only the size of the gap and its certainty vary. That's expected with 15 sessions per design, and it's why the table above shows all of them.

### Headline (experiment `exp-20261129-183057-current-store`, 30 sessions, $1.30)

| | A (clean) | B (flawed) |
|---|---|---|
| Success rate | **100%** (15/15) | **47%** (7/15) |
| Steps, successful sessions | 7.4 | 9.1 |
| Avg frustration (1-5) | 1.00 | 2.72 |
| Gave up | 0 | 8 |
| Usability score | 98.9 | 55.7 |

- **Success gap:** A − B = **+53 pts**, 95% CI [+28, +79]; z = 3.30, p = 0.001; **Fisher's exact p = 0.002**.
- **Steps and frustration** also differ strongly (Welch, both p < 0.0001). The sample ratio check passed.
- **Personas behaved differently:**
  - Jordan and Dave (low patience, on phones) quit B in all 6 of their runs.
  - Margaret and Priya mostly pushed through, frustrated.
  - Alex finished every B run.
- **Flaw detection: 75% (3 of 4).**
  - F1, the hidden cart, was surfaced in 100% of B sessions.
  - F2, Continue vs Proceed, in 93%.
  - F4, the popup, in 53%; the rest quit before reaching checkout.
  - **F3 was missed again.**
- **Unplanned findings:** the ghosts also flagged the jump from the item price to the total (tax and fee) and the missing CVC field.
- **Robustness:** replayed under 48 alternative frustration rulebooks, B converted worse and was more frustrating under every one. The gap is significant whenever impatient personas escalate faster than others (32 of 48).

### First run (experiment `exp-20261129-034056-main`, original store, $1.25)

| | A (clean) | B (flawed) |
|---|---|---|
| Success rate | **100%** (15/15) | **60%** (9/15) |
| Steps, successful sessions | 7.0 | 8.8 |
| Avg frustration (1-5) | 1.00 | 2.64 |
| Gave up | 0 | 6 |
| Usability score | 100 | 64 |

- Success gap A − B = **+40 pts**, 95% CI [+15, +65]; z = 2.74, **p = 0.006**; Fisher's exact **p = 0.017**. Steps and frustration also differ significantly (Welch, both p < 0.0001). Sample ratio check passed (15/15 per arm).
- **Personas behaved differently:** Jordan and Dave (low patience, mobile) quit B in all 6 of their runs; Margaret (low tech, high patience) finished every B run but with the highest frustration (3.78).
- **Flaw detection: 75% (3/4).** F1 cart icon was surfaced in 87% of B sessions, F2 Continue/Proceed in 87%, F4 popup in 60% (the rest quit before checkout). **F3 was missed** (see limitations). One real issue not in the ground truth was found: B's checkout has no CVC field. Zero issues were reported on A.

### Second run (experiment `exp-20261129-085419-redesign-v3`, restyled store before photos, with the rage-quit fix, $1.47)

The same 30-session design was re-run on the restyled CampusEats, with the rage-quit fix (design decision 7) in place.

| | A (clean) | B (flawed) |
|---|---|---|
| Success rate | **100%** (15/15) | **73%** (11/15) |
| Steps, successful sessions | 7.4 | 9.9 |
| Avg frustration (1-5) | 1.00 | 2.78 |
| Gave up | 0 | 4 |
| Usability score | 98.9 | 67.4 |

- **The direction and the persona pattern held.** Jordan and Dave (low patience, mobile) again accounted for every B give-up (4 of 6 of their B runs). Margaret again finished every B run with the highest frustration (3.93). Steps and frustration still differ strongly (Welch, both p < 0.0001).
- **The success gap was smaller:** +27 pts, 95% CI [+4, +49]; z-test p = 0.03, but **Fisher's exact p = 0.10, not significant**. A swing of a few sessions per arm moves the result across the 0.05 line, which is what you'd expect with 15 sessions per arm (see Limitations).
- **Flaw detection was again 75%:** F2 surfaced in 100% of B sessions, F1 and F4 in 80% each, and F3 was again missed. For the first time two mild issues were reported on A: on mobile, "Add to cart" is below the fold, and tax and the service fee only appear in the cart.

---

## Design decisions worth knowing (and why)

1. **`fill_form` tool (added beyond the original tool list).** With one field per step, B's shortest possible path took about 17 steps, so with a 15-step cap B failed because of the budget, not the UX. `fill_form` fills several visible fields in one step and keeps the 15-step / 60s guardrails meaningful.
2. **Frustration is computed, not just self-reported.** Asked directly, the model stayed politely around 2-3 no matter what, so nobody ever hit 5 and patience changed nothing. Now Claude *perceives* (reports the `obstacle`) and the code *models the persona* (turns obstacles into frustration using the traits). The model's own rating is still logged as `frustration_self` for comparison.
3. **Rage quit happens before the action**, so an impatient ghost closes the tab instead of performing the click it had chosen.
4. **Each step is a fresh request** (not a growing chat with every old screenshot), so step 15 costs about the same as step 1.
5. **Variants run interleaved in shuffled order**, so API slowdowns or flakiness hit both arms equally.
6. **Sequential by default**, with `--parallel N` available. Cost is the same either way; sequential is less flaky.
7. **Rage quit requires still being stuck (bug found and fixed).** Frustration only cools down after two calm steps, so right after a ghost solved a problem it was still at 5 for one step. The medium-patience rule counted that calm step as its "second 5" and force-quit ghosts *at the exact moment they had just closed the popup*. After CampusEats was restyled (Fraunces + Inter instead of emoji, no layout or flaw changes), a re-run had 4 of these false quits, which pushed B down to 33%. Now a step only counts toward a rage quit if the ghost reported an obstacle on it. I checked the first run `main`: all 6 of its forced quits happened while the ghost was still stuck, so its numbers are unaffected. That re-run is archived in `runs/experiments/archive/` and not used (so are the early stage-3 test runs).

## Limitations

- **LLM ghosts are more thorough than people.** They filled in *every* field including the unmarked Phone, so F3's hidden-required-field trap never triggered. Real users skip fields that look optional. Detecting "this form is too long" from behavior would need ghosts that model laziness or skipping.
- **LLMs are good at decoding ambiguity.** Every ghost guessed that "Proceed" meant checkout, so F2 showed up as hesitation and frustration, not as wrong clicks.
- **Small N.** 15 sessions per arm. Fisher's exact test is the safer p-value, and the Wald CI is approximate (it collapses at 0% or 100%). The three runs show the cost of this: the same design produced B success of 60%, 73% and 47%, with Fisher's p of 0.017, 0.10 and 0.002. Steps and frustration were stable across all three, so they're the more reliable signals at this sample size. Use `--n 5` or more when you need a firm success-rate result.
- **Frustration is a model.** The obstacle penalties are assumptions, not measured human data. The sensitivity analysis shows the frustration gap holds under every tested rulebook; the success gap depends on impatient users escalating faster, which is supported by research but not calibrated on people.
- **The ghosts are not real users.** This is a cheap early filter that catches obvious friction before (not instead of) human testing.

## Project structure

```
app.py                 Streamlit dashboard
run_one.py             one ghost, one site (CLI)
run_experiment.py      persona × variant × N experiment runner (+ --analyze)
analyze.py             experiment report (CLI)
serve_site.py          local server for both variants
config.py              all settings (reads .env)
personas.json          the 5 personas (editable)
ground_truth.json      the planted flaws + success criteria
ui/                    dashboard styles (swiss.css), the session player and the Overview replay
scripts/build_demo.py  rebuilds the Overview replay from two recorded runs
assets/                logo, icon and the replay's data
campuseats-fixed/      standalone copy of the store with the flaws fixed (static, no server needed)
ghost/
  observer.py          screenshot + numbered element extraction
  brain.py             Claude prompt + tools (and a free mock brain)
  agent.py             the observe → decide → act → log loop, guardrails, frustration model
  analysis.py          metrics, funnel, stats, usability score, LLM issue extraction
  sensitivity.py       replays logged sessions under 48 alternative frustration rulebooks
site/
  shared/              menu, prices, cart logic, styles (identical for A and B)
  variant_a/           clean UI
  variant_b/           flawed UI (each flaw has a comment)
tests/smoke_site.py    scripted check of both variants
runs/                  every run's JSON + screenshots, experiments/ manifests and reports
```
