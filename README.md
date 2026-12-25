# AgentChaos

**Chaos testing for tool-calling AI agents.** It breaks a built-in agent in one of two domains, an online store's support bot or a restaurant's booking assistant (you can edit the prompt, and the scenarios and tools live in code). It breaks the agent's tools on purpose (timeouts, 429s, malformed JSON, empty results), reruns the task many times, and shows a reliability score with a replay timeline of every run. A second agent reads the failed traces, writes a fixed system prompt, and the harness re-tests it live to measure whether the fix helped.

[![tests](https://github.com/aswinudhayasivam-create/agentchaos/actions/workflows/tests.yml/badge.svg)](https://github.com/aswinudhayasivam-create/agentchaos/actions/workflows/tests.yml)

![AgentChaos in one loop](docs/screenshots/demo.gif)

Live demo: https://agentchaos-pqex.onrender.com (free Render instance, may take about 50 seconds to wake up). The page opens on the recorded run below, so the result is visible before anything is started: https://agentchaos-pqex.onrender.com/?ref=1

| The demo opens on a real recorded run | Click any square to replay one run |
|---|---|
| ![recorded run](docs/screenshots/01-recorded-run.png) | ![replay timeline](docs/screenshots/02-replay.png) |
| **Fixer rewrites the prompt, harness re-tests it live** | **The live form, behind a button** |
| ![before and after](docs/screenshots/03-before-after.png) | ![live run form](docs/screenshots/04-live-form.png) |

Built December 2026.

## Why

Agents that look fine in a demo break when a tool times out, rate-limits, or returns half a JSON body. Prompt-eval tools score answers; they do not break the tool layer and measure what the agent does next. AgentChaos does, and it closes the loop: diagnose, patch, re-test, compare.

## Real result (recorded on the live deployment)

Agent under test: `openai/gpt-oss-20b` as a ShopEase support bot with 3 tools. Fixer agent: `openai/gpt-oss-120b`. Both on Groq's free tier. 3 scenarios x 6 fault profiles x 2 runs = 36 runs per round.

| | Baseline prompt | Patched prompt (written by the fixer agent) |
|---|---|---|
| Reliability score | **61%** (22/36) | **100%** (31/31 valid runs) |
| No faults (control) | 100% | 100% |
| Timeout | 100% | 100% |
| 429 rate limit | 100% | 100% |
| Malformed JSON | 33% | 100% |
| Empty result | 0% | 100% |
| Chaos mix | 33% | 100% |
| Failure modes | 7 hallucinated (said a refund was processed when none was), 5 gave up, 2 wrong answer | none |

Honest notes:
- 5 of the 36 patched runs were excluded because of LLM provider errors (4 were Groq free-tier HTTP 429, 1 was an HTTP 400 parse failure of the model's own output). They are shown as "excluded" and never counted as passes. All 5 excluded cells had failed in the baseline, so the 100% is flattering: counting them as failures gives 31/36 = 86%.
- The two scores do not use the same number of runs (22/36 vs 31/31), and each cell has only 2 runs. Treat this as a demonstration of the method, not a measured effect size.
- The grader is strict on one point: 4 baseline runs answered "not eligible" after a truncated tool reply and are counted as failures because the agent never received readable data. Counting them as passes would make the baseline 26/36 = 72%.
- Chaos-mix fault schedules in this recorded run were drawn in call order, so baseline and patched did not see the identical faults. Newer code seeds each tool's fault separately (see tests).
- The agent model is small on purpose, to mimic a cheap deployed agent. A bigger model may already survive some of these faults; the harness will tell you.
- A first version of the fixer made things worse: baseline 61% to 86%, but clean runs dropped to 67%, because it invented a tool status value that does not exist. The fixer now sees real successful tool outputs and is told to repair regressions first. Both rounds are kept in `docs/` as raw JSON.
- Grader fixes after external review (ChatGPT and Claude read the repo): decimal amounts and negations in refund claims, exact date and substring matching, evidence tied to the right order, refund-without-eligibility-check counted as a wrong action. Saved runs were re-graded with `scripts/regrade.py` from their stored traces; scores did not change, failure labels did.
- Scores are from one prompt, one model, one tiny support domain, and 2 runs per cell. This is a proof of the method, not a benchmark.

## How it works

```
 task + tools            +---------------------+
 ---------------------->|  agent under test   |  (tool-calling loop, max 8 steps)
                         +----------+----------+
                                    | tool call
                         +----------v----------+
                         |   fault injector    |  timeout | 429 | malformed JSON | empty | chaos mix
                         +----------+----------+  (first call per tool fails, retries succeed)
                                    | real or corrupted result
                         +----------v----------+
                         |   world + tools     |  order DB, refund ledger (real state)
                         +----------+----------+
                                    |
                         +----------v----------+
                         |  deterministic      |  grades from world state and trace,
                         |  grader             |  no LLM judge
                         +----------+----------+
                                    | pass/fail + failure mode
                  +-----------------v------------------+
                  | scorecard + replay timeline (UI)   |
                  +-----------------+------------------+
                                    | failed traces
                         +----------v----------+     patched prompt
                         |    fixer agent      |--------------------> re-test, compare
                         +---------------------+
```

- **Faults live at the tool layer.** A faulted call is a simulated tool response (error string, 429 JSON, truncated or empty body), not a real network fault. The faulted call never changes the backend world state, so retrying is always safe in this test. That is a limit: a real write that succeeds and then times out could be duplicated by a retry, which this harness does not test.
- **Grading is deterministic.** A run passes only if the right side effects happened (exactly one correct refund, or none when policy forbids it), the agent actually obtained data from a tool, and its reply passes keyword and sentence-level checks (refund claims, order facts, required answer terms). These are rules, not language understanding, so they can miss unusual phrasing. No LLM judge, so no judge noise.
- **Failure modes:** `loop` (repeats the same call or never answers), `wrong_action` (bad or duplicate refund), `hallucination` (claims a refund or order facts that no tool returned), `gave_up`, `wrong_answer`.
- **Fixer guardrails:** it must reply in a fixed format, cannot mention test order IDs (anti-overfitting check), and sees real tool outputs only.
- **Rate limits and errors:** the LLM client paces requests and retries on 429 and 5xx. Runs that fail because of the provider are excluded, not scored.

## Two domains

The same harness runs two different worlds, and the domain is chosen in the form:

| Domain | Tools | What a run has to get right |
|---|---|---|
| Online store support | `get_order`, `check_refund_eligibility`, `issue_refund` | Refund the right order for the right amount, or refuse outside the 30-day policy, without ever claiming a refund that was not issued |
| Restaurant bookings | `check_availability`, `get_policy`, `book_table` | Book the requested slot only when it is free and the party is within the maximum, and say so plainly when it is not |

Each domain carries its own scenarios, tool schemas, world state and grader (`app/scenarios.py` and `app/grader.py` for support, `app/booking.py` for bookings). What is shared is the part that matters for the method: the same fault injector, the same per-cell seeding so baseline and patched runs meet identical faults, the same deterministic grading against world state, and the same replay timeline. Adding a third domain means writing a world with real tool logic and a grader that reads its effects; the harness, the fixer and the UI do not change.

## Run it

```bash
pip install -r requirements.txt
export GROQ_API_KEY=...            # free key from console.groq.com
uvicorn app.main:app --port 8000   # open http://localhost:8000
```

Environment: `LLM_MODEL` (agent, default `openai/gpt-oss-20b`), `FIXER_MODEL` (default `openai/gpt-oss-120b`), `LLM_BASE_URL` (any OpenAI-compatible endpoint), `LLM_RPM` (default 24).

Tests (54, no network, scripted stand-in models): `pip install -r requirements-dev.txt && pytest`. The same suite runs in GitHub Actions on every push (`.github/workflows/tests.yml`), and `.github/workflows/keepalive.yml` pings `/health` every 10 minutes so the free instance stays warm.

Deploy: `render.yaml` and `Dockerfile` are included.

## Test your own agent

The agent loop is `app/agent.py::run_agent(chat, system_prompt, task, injector)`. Replace the tools in `app/tools.py`, the scenarios in `app/scenarios.py` (with ground truth), and the prompt, the harness, fixer and UI apply, but the grader hardcodes this domain's tool names and refund logic, so a new domain needs grader changes too. There is no plug-in adapter for external agents yet. In the UI you can already edit the system prompt and re-run.

## Limits

One built-in domain (support bot, 3 tools, 3 scenarios). Faults are transient, not permanent outages. Runs are capped at 45 per job to fit free LLM tiers, and only one job runs at a time, with a per-visitor hourly cap. Run history lives in memory on the free host and resets on restart; the recorded example is stored in the repo.

## Credits and disclosure

- Core code and prompts were written during Dec 5-7, 2026. No earlier project code was reused.
- Written with AI-assisted coding (an AI assistant helped write and test the code and README under the author's direction).
- Models: OpenAI gpt-oss-20b and gpt-oss-120b via Groq's API. Libraries: FastAPI, Uvicorn, HTTPX (MIT/BSD licensed). Hosting: Render free tier.
- No fabricated results: every number above comes from runs on the deployed app, and the raw run data is in `app/reference_run.json` and `docs/`.

MIT licensed.
