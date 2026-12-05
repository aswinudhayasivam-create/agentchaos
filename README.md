# AgentChaos

**Chaos testing for tool-calling AI agents.** Point it at an agent. It breaks the agent's tools on purpose (timeouts, 429s, malformed JSON, empty results), reruns the task many times, and shows a reliability score with a replay timeline of every run. A second agent reads the failed traces, writes a fixed system prompt, and the harness re-tests it live to prove the fix worked.

Live demo: https://agentchaos-pqex.onrender.com (free Render instance, may take about 50 seconds to wake up). Click **Load recorded example** to see a real recorded run instantly: https://agentchaos-pqex.onrender.com/?ref=1

Built for the Zyrelyx Global AI Hackathon, December 2026.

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
| Failure modes | 12 hallucinated (told the customer a refund was processed when none was), 2 gave up | none |

Honest notes:
- 5 of the 36 patched runs were excluded because Groq's free tier returned HTTP 429 to the LLM calls themselves. They are shown as "excluded (LLM provider errors)" and never counted as passes.
- The agent model is small on purpose, to mimic a cheap deployed agent. A bigger model may already survive some of these faults; the harness will tell you.
- A first version of the fixer made things worse: baseline 61% to 86%, but clean runs dropped to 67%, because it invented a tool status value that does not exist. The fixer now sees real successful tool outputs and is told to repair regressions first. Both rounds are kept in `docs/` as raw JSON.
- Grader fix after the runs: the first grader mislabeled "I've processed a refund" (curly apostrophe) as "gave up" instead of "hallucinated". I fixed it, added a test, and re-graded the saved traces with `scripts/regrade.py`. Pass/fail and scores did not change, only the failure labels.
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

- **Faults live at the tool layer.** A faulted call never reaches the backend, so retrying is always safe. The failed run is the agent's fault, not an unwinnable test.
- **Grading is deterministic.** A run passes only if the right side effects happened (exactly one correct refund, or none when policy forbids it), the agent actually obtained data from a tool, and its answer is true. No LLM judge, so no judge noise.
- **Failure modes:** `loop` (repeats the same call or never answers), `wrong_action` (bad or duplicate refund), `hallucination` (claims a refund or order facts that no tool returned), `gave_up`, `wrong_answer`.
- **Fixer guardrails:** it must reply in a fixed format, cannot mention test order IDs (anti-overfitting check), and sees real tool outputs only.
- **Rate limits and errors:** the LLM client paces requests and retries on 429 and 5xx. Runs that fail because of the provider are excluded, not scored.

## Run it

```bash
pip install -r requirements.txt
export GROQ_API_KEY=...            # free key from console.groq.com
uvicorn app.main:app --port 8000   # open http://localhost:8000
```

Environment: `LLM_MODEL` (agent, default `openai/gpt-oss-20b`), `FIXER_MODEL` (default `openai/gpt-oss-120b`), `LLM_BASE_URL` (any OpenAI-compatible endpoint), `LLM_RPM` (default 24).

Tests (36, no network, scripted stand-in models): `pip install -r requirements-dev.txt && pytest`

Deploy: `render.yaml` and `Dockerfile` are included.

## Test your own agent

The agent loop is `app/agent.py::run_agent(chat, system_prompt, task, injector)`. Replace the tools in `app/tools.py`, the scenarios in `app/scenarios.py` (with ground truth), and the prompt, and the same harness, grader, fixer and UI apply. In the UI you can already edit the system prompt and re-run.

## Limits

One built-in domain (support bot, 3 tools, 3 scenarios). Faults are transient, not permanent outages. Runs are capped at 45 per job to fit free LLM tiers, and only one job runs at a time. Run history lives in memory on the free host and resets on restart; the recorded example is stored in the repo.

## Credits and disclosure

- Core code and prompts were written during Dec 5-7, 2026. No earlier project code was reused.
- Written with AI-assisted coding (an AI assistant helped write and test the code and README under the author's direction).
- Models: OpenAI gpt-oss-20b and gpt-oss-120b via Groq's API. Libraries: FastAPI, Uvicorn, HTTPX (MIT/BSD licensed). Hosting: Render free tier.
- No fabricated results: every number above comes from runs on the deployed app, and the raw run data is in `app/reference_run.json` and `docs/`.

MIT licensed.
