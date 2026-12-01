# Ghost Users

**[Open the live demo](https://ghost-users.streamlit.app)**

[![Ghost Users: a recorded race of one persona on a clean and a flawed version of the same store](assets/screenshot-overview.png)](https://ghost-users.streamlit.app)

AI test users that walk through a website, think out loud and give up where real customers would.

Final project, MSBA Digital Product Management. The demo shows every recorded session and result; live runs in the hosted version are passcode-protected because they use paid API calls.

## Claude skill: run Ghost Users on your own site

Ghost Users ships as a Claude skill, so anyone using Claude Code can test two versions of their own site without building an A/B test or a ghost. You ask in plain words; Claude sets everything up, runs the personas and reports back.

**Requirements:** [Claude Code](https://claude.com/claude-code), Python 3.11+, Git, and an Anthropic API key (the ghosts call the API; about $0.05 per session).

### Install

Option 1, as a plugin (recommended, updates with one command). In a terminal:

```
claude plugin marketplace add yashasvarma14/ghost-users
claude plugin install ghost-users@ghost-users
```

or, inside a Claude Code session, `/plugin marketplace add yashasvarma14/ghost-users` and then `/plugin install ghost-users@ghost-users`. Start a new session afterwards so Claude picks it up.

Option 2, as a standalone skill. Copy the `skills/ghost-users` folder from this repo into `~/.claude/skills/` (all your projects) or into a project's `.claude/skills/` folder. On first use the skill clones this repo to `~/.ghost-users` and keeps its data in `~/.ghost-users-data`.

### Add your API key

Either set `ANTHROPIC_API_KEY` in your environment, or put a line `ANTHROPIC_API_KEY=...` in the skill's data folder's `.env` file; on first use Claude tells you the exact path. Add it yourself: the skill never asks you to paste a key into the chat.

### Use it

Ask Claude, for example:

- *“Send in the ghosts: compare staging.mysite.com with mysite.com on ‘start a free trial’.”*
- *“Which of these two checkout pages works better for finding the shipping cost? A: … B: …”*
- *“Send in the ghosts on the CampusEats demo”* (no site of your own needed: runs the bundled store with four planted flaws).

Or call it directly with `/ghost-users:ghost-users`.

What Claude does:

1. The first time, sets up its own Python environment and browser (a few minutes, once).
2. Confirms the two URLs, the goal and the size, and states the cost before spending anything: a quick look is 10 sessions (5 personas × 2 versions, about $0.50); a result worth deciding on is 30 sessions (about $1.50).
3. Runs every persona on both versions in a real browser.
4. Reports the verdict and how sure it is (Fisher’s exact test), a table of success, steps, frustration and give-ups per version, which personas struggled, and the top issues with quotes from the ghosts, plus the caveats.
5. Offers the dashboard to replay any session step by step.

Only test sites you own or are allowed to test. Ghosts stay on each start URL’s domain and type only obviously fake data, but don’t point them at a live checkout that charges real money. On your own sites success is what each ghost reports, since orders can only be verified on the bundled test store.

### Update or remove

```
claude plugin update ghost-users@ghost-users
claude plugin uninstall ghost-users@ghost-users
```

---

## Abstract

Usability testing finds friction before it reaches customers, but each round requires recruiting participants, running sessions and reviewing recordings, so small design changes often ship untested. This project asks whether AI agents with defined personas can serve as an inexpensive first round of testing. Each agent ("ghost") is given a persona, a goal and control of a real browser, and it records what it sees, does and thinks at every step. To evaluate the approach against a known answer, I built a small food-ordering store in two versions: a clean one and one with four usability flaws planted and documented in advance. Across three runs of a 30-session experiment, every ghost completed the clean store, while completion on the flawed store ranged from 47% to 73%. In the headline run the difference was statistically significant (Fisher's exact p = 0.002), and the ghosts described three of the four planted flaws in their own words without access to the answer key. The method cost about $0.05 and 30 seconds per session. It does not replace human testing: the agents read more carefully than people do, and the frustration model is an assumption that has not yet been calibrated against human sessions.

## Motivation

Most design decisions are validated after launch through conversion metrics, by which point the friction has already cost customers. Moderated usability testing finds problems earlier, but it is slow and expensive enough that teams reserve it for large changes. Nielsen and Landauer (1993) showed that about five users per round uncover most usability problems, while comparing two designs quantitatively needs closer to twenty users per group (Nielsen, 2006). Between testing nothing and recruiting forty people there is a gap, and most small product changes fall into it.

Recent language models can operate a web browser from screenshots. That raised a product question that sits where this program meets: product thinking (funnels, A/B tests, why users abandon), analytics (experimental design and inference) and a new technology. If agents can behave enough like distinct kinds of users, they could fill that gap as a screening step before human testing.

## Research question and hypotheses

**Can AI personas act as a first round of usability testing, good enough to tell a flawed design from a clean one and explain why?**

- **H1.** Personas complete the task less often on the flawed design than on the clean one.
- **H2.** Without seeing the answer key, the personas' think-aloud comments identify the planted flaws.
- **H3.** Persona traits matter: low-patience personas abandon the flawed design more often than patient ones.

## Method

### The agent loop

Each session is a loop of four steps, repeated until the ghost finishes, gives up or reaches its step budget.

1. **Observe.** The ghost receives a screenshot of the visible screen and a numbered list of the interactive elements currently in view, for example `[7] button "Add to cart"`. Referring to elements by number is far more reliable than asking a model for pixel coordinates, an idea closely related to set-of-mark prompting (Yang et al., 2023). Only on-screen elements are listed, so a ghost cannot "see" a footer link that a person would have to scroll to find. Unlabeled controls appear as `(no text)`, which is how they would reach a screen reader.
2. **Decide.** One call to Claude receives the persona, the goal, a short history and the observation, and must answer with exactly one action (`click`, `type`, `fill_form`, `select`, `scroll`, `go_back`, `finish` or `give_up`). Each action must include a first-person thought, a self-rated frustration score and the obstacle the ghost just encountered. The API's strict schema mode guarantees these fields are present.
3. **Act.** Playwright performs the action in a real Chromium browser. Failures are reported back as a person would experience them ("something seems to be covering it"), not as software errors.
4. **Log.** The step, URL, action, thought, frustration, obstacle and a screenshot are saved, so every session can be replayed and re-analyzed without running it again.

Safeguards limit each session to 15 steps and 60 seconds, block navigation away from the test site, and replace anything resembling a real card number with the standard `4242 4242 4242 4242` test card.

### Personas

Five personas were defined, each with traits drawn from published research on how shoppers behave.

| Persona | Age | Device | Tech comfort | Patience | Grounding |
|---|---|---|---|---|---|
| Jordan, student between classes | 20 | mobile | high | low | Mobile carts are abandoned more often than desktop ones (Contentsquare); attention on the move comes in short bursts (Oulasvirta et al., 2005) |
| Margaret, first-time online orderer | 68 | desktop | low | high | Older adults report lower confidence using new devices (Pew Research Center, 2017) |
| Priya, budget-conscious comparer | 26 | desktop | medium | medium | Unexpected extra costs are the most cited reason for abandoning checkout (Baymard Institute) |
| Dave, distracted parent | 41 | mobile | medium | low | As for Jordan |
| Alex, power user | 29 | desktop | high | medium | Users expect a site to work like the sites they already know (Jakob's Law, NN/g) |

Traits change behavior in code, not only in the prompt. An early pilot showed why: when asked to rate its own frustration, the model stayed politely near 2 out of 5 regardless of what happened, so patience had no effect. I therefore separated perception from personality. The model reports which obstacle it hit, and a fixed rule converts obstacles into frustration according to the persona.

| Trait | Effect |
|---|---|
| Patience | Step budget of 12, 14 or 15. Each obstacle adds 2 frustration points for low patience and 1 otherwise. A low-patience ghost quits the first time frustration reaches 5 while it is still stuck, a medium one after two such steps in a row, and a high one never quits on frustration alone. |
| Tech comfort | Low comfort adds 1 point when the ghost meets an unclear label or cannot find something, and the ghost is told to read literally and avoid unlabeled icons. |
| Device | Mobile personas use Playwright's iPhone 13 emulation (viewport, user agent and touch). |

Frustration falls by one point after two calm steps in a row. The model's own rating is still logged for comparison.

### Test environment with a known answer

To judge whether the ghosts find real problems, the problems had to be known in advance. CampusEats is a small campus food store (menu, item, cart, checkout, confirmation) built in two variants that share the same menu, prices, cart logic and photos and differ only in their interface.

- **Variant A (clean):** a labeled cart with an item count, a "View cart" link after adding, one clear checkout button and a four-field checkout with inline errors.
- **Variant B (flawed)** contains four planted flaws, documented in `data/ground_truth.json` before any testing:
  - **F1.** The cart is only a small, faded, unlabeled icon in the footer, and the "Added." message disappears after two seconds.
  - **F2.** The cart offers two identical buttons, "Continue" (which returns to the menu) and "Proceed" (which goes to checkout).
  - **F3.** The nine-field checkout requires a phone number but does not mark it as required, and its error message does not name the field.
  - **F4.** A promotional popup covers the "Place order" button and can only be closed with a small, low-contrast ×.

The goal for every session was "Order one burrito and check out for under $15." Success was verified from the order actually placed on the confirmation page, not from the ghost's claim that it had finished.

### Experimental design

Five personas each attempted both variants three times, for 30 sessions per experiment. Sessions ran in shuffled, interleaved order so that any slowdown or instability in the API affected both variants equally. The full experiment was run three times as the store's visual design changed, while its flaws, prices and page flow stayed identical.

### Measures and analysis

- **Task success**, compared with a two-proportion z-test, a 95% confidence interval on the difference and Fisher's exact test, which is the more reliable test at this sample size.
- **Steps to completion** and **average frustration**, compared with Welch's t-test.
- **Sample-ratio check**, a chi-square test that each variant received the planned number of sessions.
- **Funnel**, the share of sessions reaching each page.
- **Flaw detection.** One model call reads every thought from a variant and extracts a de-duplicated list of issues with supporting quotes. This call never sees the answer key. A second, separate call matches each issue to a planted flaw or to none. Detection is reported both as the number of flaws found and as the share of B sessions in which each flaw was raised.

## Results

| Run | Store version | Completed on A | Completed on B | Fisher's exact p | Flaws found |
|---|---|---|---|---|---|
| **Headline** | current (restyled, with photos) | **100%** | **47%** | **0.002** | 3 of 4 |
| First run | original | 100% | 60% | 0.017 | 3 of 4 |
| Second run | restyled, before photos | 100% | 73% | 0.10 | 3 of 4 |

I treat the current-store run as the headline because it uses the store shown in the dashboard, so its numbers match every session replay. All three runs are reported because, at 15 sessions per variant, the size of the gap varies from run to run.

### Headline run (30 sessions, $1.30)

| | A (clean) | B (flawed) |
|---|---|---|
| Task success | 100% (15/15) | 47% (7/15) |
| Steps, successful sessions | 7.4 | 9.1 |
| Average frustration (1 to 5) | 1.00 | 2.72 |
| Gave up | 0 | 8 |

- **H1 is supported.** The success gap was 53 points (95% CI 28 to 79; z = 3.30, p = 0.001; Fisher's exact p = 0.002). Steps and frustration also differed (Welch, both p < 0.0001), and the sample-ratio check passed.
- **H2 is partly supported.** The ghosts raised F1 in every B session, F2 in 93% and F4 in 53%; the remaining sessions ended before reaching the popup. F3 was never raised. The ghosts also reported two issues that were not planted: the jump from item price to total once tax and a service fee are added, and the missing CVC field on B's checkout.
- **H3 is supported.** Jordan and Dave, the two low-patience mobile personas, abandoned B in all six of their sessions. Margaret and Priya mostly finished despite high frustration, and Alex finished every B session.

### Robustness of the frustration model

Because frustration is computed from logged obstacles, every recorded session can be replayed under different rules without new API calls. I replayed all sessions under 48 alternative rulebooks, varying the penalty for impatient personas (+1, +2, +3), the penalty for everyone else (+1, +2), the low-tech penalty (0, +1), the quit threshold (4, 5) and the cool-down (two or three calm steps). Replaying with the original rules reproduces every logged outcome exactly.

In the headline run, B converted worse and was more frustrating than A under all 48 rulebooks. The success gap remained significant in 32 of 48, specifically whenever impatient personas escalate faster than others. The other parameters did not change the conclusion. The result therefore rests on one assumption, that impatient users lose patience faster, which the research on mobile abandonment supports in direction but not yet in size.

## Discussion

The ghosts separated the clean design from the flawed one in every run, and their failures clustered where the planted flaws were, which is the main requirement for a screening tool. The differences between personas were also behavioral, not just stylistic: the same flaw that stopped an impatient phone user was an irritation to a patient desktop user. That is the kind of evidence a product team needs when deciding which flaw to fix first.

The missed flaw is informative. F3 relies on people skipping a field that looks optional, but the ghosts filled in every field, including the unmarked phone number, so the trap never triggered. Likewise, every ghost guessed correctly that "Proceed" meant checkout, so F2 appeared as hesitation and frustration rather than wrong clicks. Language-model agents appear to be more diligent readers than people, which makes them good at noticing confusing interfaces and poor at reproducing careless behavior.

## Limitations

- **Sample size.** With 15 sessions per variant, the B success rate moved between 47% and 73% across identical designs, and the second run was not significant on its own. Steps and frustration were stable across all three runs and are the more reliable signals at this scale.
- **The frustration model is an assumption.** The penalties are design choices, not measured human data. The sensitivity analysis shows which conclusions depend on them, but the model has not been calibrated against human sessions. That is the most important next step.
- **Agents are not users.** They read more carefully and decode ambiguity better than people, so flaws that depend on inattention are likely to be missed.
- **One task on one site.** The test store was built for this study. Results on larger, real sites with longer journeys may differ.

## Design decisions

- **A `fill_form` action.** With one field per step, the shortest path through B's checkout took about 17 steps, so a 15-step budget would have failed B because of the budget rather than the design. Filling several visible fields in one step keeps the step budget meaningful.
- **Each step is a fresh request** containing only a short text history, not a growing conversation with every earlier screenshot, so the fifteenth step costs about the same as the first.
- **Quitting happens before the action.** An impatient ghost closes the tab instead of performing the click it had already chosen.
- **Quitting requires still being stuck.** In an earlier version, a ghost could be forced to quit on the step right after it had solved a problem, because its frustration had not yet cooled down. A re-run exposed four such false quits. A step now counts toward quitting only if the ghost reported an obstacle on it. I confirmed that all six forced quits in the first run occurred while the ghost was still stuck, so its results were unaffected. The affected re-run is archived and excluded from the results.

## Reproducing the results

Requires Python 3.11 or later and an Anthropic API key.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
copy .env.example .env    # then add your API key to .env
```

| Command | Purpose |
|---|---|
| `python scripts/run_experiment.py --url-a <url> --url-b <url> --goal "<task>" --n 1` | Compares two versions of your own site (5 personas × 2 versions = 10 sessions) |
| `python scripts/run_experiment.py --analyze` | Runs the full 30-session experiment and prints the analysis (about $1.50 and 13 minutes; asks before spending) |
| `streamlit run app.py` | Opens the dashboard with the three published experiments |
| `python scripts/run_one.py --persona margaret --variant B` | Runs a single session, printed step by step |
| `python -m ghost.sensitivity` | Replays the headline run under the 48 alternative rulebooks |
| `python tests/smoke_site.py` | Scripted check that both variants work and all four flaws are present |

The saved results can be browsed in the dashboard without an API key; running new sessions requires one.

## Repository structure

```
app.py              the dashboard (Streamlit entry point)
skills/             the Claude skill that runs Ghost Users on any two sites
.claude-plugin/     the Claude Code plugin and marketplace manifests
ghost/              the engine: agent loop, observation, Claude prompts, frustration model,
                    analysis, sensitivity replay, and config
scripts/            command-line tools: run_one, run_experiment, analyze, serve_site, build_demo
data/               the five personas (with research grounding) and the planted-flaw answer key
store/              the CampusEats test store: shared code, variant_a, variant_b, and fixed/
                    (a standalone copy with the flaws fixed)
ui/                 dashboard styles, session player and replay
assets/             logo, icon, screenshot and the replay's data
runs/               logged sessions and reports for the three published experiments
tests/              scripted check that both store variants work and all four flaws exist
```

## Credits

Visual work and design by Claude (Anthropic): the dashboard's interface and styling, the session player and replay, and the look of the CampusEats test store.

## References

- Baymard Institute. *Cart & Checkout Abandonment Rate Statistics.* https://baymard.com/blog/cart-abandonment-rate
- Contentsquare. *Shopping Cart Abandonment Rate Statistics.* https://contentsquare.com/blog/shopping-cart-abandonment-rate-statistics/
- Nielsen, J. (2006). *Quantitative Studies: How Many Users to Test?* Nielsen Norman Group.
- Nielsen, J., & Landauer, T. K. (1993). A mathematical model of the finding of usability problems. *Proceedings of INTERCHI '93*, 206–213.
- Nielsen Norman Group. *Jakob's Law of Internet User Experience.* https://www.nngroup.com/videos/jakobs-law-internet-ux/
- Oulasvirta, A., Tamminen, S., Roto, V., & Kuorelahti, J. (2005). Interaction in 4-second bursts: The fragmented nature of attentional resources in mobile HCI. *Proceedings of CHI 2005*, 919–928.
- Pew Research Center (2017). *Barriers to Adoption and Attitudes Towards Technology.* https://www.pewresearch.org/internet/2017/05/17/barriers-to-adoption-and-attitudes-towards-technology/
- Yang, J., Zhang, H., Li, F., Zou, X., Li, C., & Gao, J. (2023). Set-of-Mark Prompting Unleashes Extraordinary Visual Grounding in GPT-4V. arXiv:2310.11441.
