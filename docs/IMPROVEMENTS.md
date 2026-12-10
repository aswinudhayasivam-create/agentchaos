# Changes from the external review

On 10 December 2026 the project was put to two outside models for a review: Claude (Sonnet 5.5,
high effort) and Gemini (Hydrogen, high thinking). They independently landed on the same five
gaps. This branch applies the four that can be fixed in code, plus the demo work that changes no
number at all.

Nothing here is deployed. `main` and the live demo are untouched, and `app/reference_run.json` was
**not** regenerated, so the submitted numbers and the walkthrough video still describe it.

## What changed

| Change | Where | Why the reviewers asked for it |
|---|---|---|
| The demo opens on the recorded run; the live form is behind a **Run a live test** button | `app/static/app.js`, `index.html` | A judge's first impression was an empty form on a cold free-tier host |
| Screenshots and a short GIF in the README, plus a CI badge and a keep-alive ping | `README.md`, `docs/screenshots/`, `.github/workflows/` | No pictures of the product anywhere, and the free instance sleeps after 15 idle minutes |
| Fault schedules seeded per cell, keyed on (scenario, fault type, run index) | `app/faults.py::fault_seed`, `app/harness.py` | Baseline and patched runs must face the *same* faults before the before/after means anything |
| Provider errors re-run instead of dropped | `app/harness.py::execute`, `app/llm.py::retry_wait` | 5 of 36 runs died of a 429 and were excluded, which weakens every number |
| Negation-aware grader that checks tool-call order and tool results | `app/grader.py` | Claim detection was sentence-level phrase matching and the read-before-quote check ignored which order was read |
| A fourth scenario, held out from the fixer and scored separately | `app/scenarios.py`, `app/fixer.py`, `app/harness.py` | A prompt tuned on the same three scenarios it is scored on proves nothing |
| Resumable overnight benchmark (train seeds vs held-out seeds) | `scripts/benchmark.py` | The 2-runs-per-cell sample is the weakest part of the evidence |

## The changes in detail

**Seeded faults.** `fault_seed(scenario, profile, run_index)` hashes the cell identity with blake2s
(not Python's salted `hash()`), and every chaos decision is drawn from `Random(seed:tool:nth call)`.
The same cell now faces the same fault sequence in a baseline job and a patched job, in any order,
across processes. `tests/test_core.py::test_baseline_and_patched_face_the_same_faults` runs two jobs
that list their cells in opposite orders and compares the injected schedule cell by cell.

**Retry with backoff.** `retry_wait()` honours `Retry-After`, then Groq's "try again in 4.5s" body
text, then falls back to exponential backoff with jitter, capped at 60 s. On top of that,
`execute()` re-runs any cell that died of a provider error, with the same seed, up to
`INFRA_RETRIES` times (default 2), so a benchmark completes instead of losing runs. A run that keeps
failing stays visible as `infra_error` and is still never counted as a pass.

**Grader.** Three changes, all deterministic, no LLM judge:
- Negation is scoped to its clause, and idioms are not negations: "no problem, your refund has been
  processed" is a claim, "I cannot confirm the refund was processed" is not.
- The value the agent quotes must appear in a successful tool result. `$49.99`, `41 days` and
  `2026-12-09` are checked against what the tools actually returned, so a right answer reached by
  luck no longer passes.
- A refund must follow a successful eligibility check **for that order**. The old check accepted an
  eligibility result for any order.

**Held-out scenario.** `refund_before_delivery` (order A1005, still `processing`) is never shown to
the fixer: `fixer.learning_results()` filters it out of the diagnosis, the failure counts and the
tool examples. The summary reports in-distribution and held-out rates side by side, and the UI shows
both.

**Demo.** The page loads `/api/reference` on first paint and renders the recorded run; the setup
form is hidden until **Run a live test** is clicked, and `?live=1` opens it directly. `?ref=1` and
`?ref=1&replay=a-7` deep links still work.

**CI and keep-alive.** `.github/workflows/tests.yml` runs the suite on every push (no network, no
secrets, under a minute including the install). `.github/workflows/keepalive.yml` pings `/api/health` every 10 minutes so the
free Render instance is warm when a judge opens it. GitHub only runs scheduled workflows from the
default branch, and pauses them after 60 days of repo inactivity, so the ping only starts working
once this is merged.

## Evidence that the recorded numbers still hold

The new grader was run over all 67 stored traces in `app/reference_run.json` (baseline 36, patched
31). Every run keeps its recorded pass/fail and failure mode; only the wording of `why` changes on
some runs.

```
baseline 61 -> 61  {'loop': 0, 'wrong_action': 0, 'hallucination': 7, 'gave_up': 5, 'wrong_answer': 2}
patched  100 -> 100 {'loop': 0, 'wrong_action': 0, 'hallucination': 0, 'gave_up': 0, 'wrong_answer': 0}
```

`scripts/regrade.py app/reference_run.json` reproduces this at any time. The stricter grader
therefore does not retroactively change the submitted result; it only changes what future runs are
held to.

## Verification

Each change was exercised five times, in the way that fits it:

| What | How | Result |
|---|---|---|
| Whole suite | `pytest -q`, five runs | 70 passed, five times |
| Recorded run unchanged | regrade all 67 stored traces, five runs | 0 label flips, 61 and 100 reproduced, five times |
| Landing view | page loaded headless five times | setup hidden, recorded run rendered, five times |
| Live form | `?live=1` loaded five times | form shown, intro hidden, five times |
| Seeded faults | two jobs in opposite cell order, five separate processes | identical fault plans and identical seeds, five times |
| Held-out scenario | fixer prompt inspected for the scenario name, answer text and order id | no leak, five times |
| `/health` | five requests | 200 with `ok:true`, five times |
| CI | fresh venv, `pip install -r requirements-dev.txt`, `pytest` | 70 passed |

## Not done, and why

- **The overnight benchmark was not run.** `scripts/benchmark.py` is written, tested and resumable,
  but it needs a Groq API key and this environment has no readable one. Run it with
  `GROQ_API_KEY=... python scripts/benchmark.py --runs-per-cell 5 --train-runs 3`. It checkpoints
  every run to JSONL, so it can be stopped and restarted.
- **No ablation arm.** Comparing the fixer's prompt against a hand-written generic hardening prompt
  is the cleanest way to answer "does the trace-driven loop actually beat a good prompt?", and it is
  a day of work, not an hour.
- **No failure-mode taxonomy card in the UI.** The chips and the replay cover the same ground for now.
- **The badge and the keep-alive only start working after merge**, because GitHub reads both from the
  default branch.

## Other things found while doing this

- `MAX_RUNS_PER_JOB` was 45 while the default matrix with a fourth scenario is 4 x 6 x 2 = 48, so the
  default two runs per cell would have been rejected. Raised to 60.
- Chaos faults were seeded from the cell's position in the job (`idx`), not from the cell itself, so
  a patched job with a different cell count silently got a different fault schedule.
- `_checked_eligibility()` ignored the order id, so a refund for A1001 passed as long as eligibility
  had been checked for *some* order.
- The per-visitor rate limit trusts the first `X-Forwarded-For` entry, which a determined visitor can
  spoof to get more runs out of the free tier. Left as is: it is a soft guard against quota burn,
  not a security boundary, and the fix (signed proxy headers) is more moving parts than the demo
  needs.
- `scripts/regrade.py` rewrites the file it is given in place. It was run on a copy here; the repo's
  `app/reference_run.json` is untouched.
