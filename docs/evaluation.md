# Evaluation

The `evaluation/` package measures the parts of Proscout that use an LLM. You run it from the console
under **Evaluation**, or through `/api/v1/evals/*`.

## Suites

| Suite | File | What it measures | Cost |
|---|---|---|---|
| Writer quality | `evaluation/suites/writer.py` | Runs the real Message Writer on temporary fictional leads, checks code rules, then scores each email with the judge | LLM calls |
| Claim guard | `evaluation/suites/claim_guard.py` | Whether `services/claim_check.py` catches planted statistics, and how many false alarms it raises | Free (no LLM) |
| Reply intent | `evaluation/suites/reply_intent.py` | Accuracy of the reply classifier on labeled replies | LLM calls |

Cases live in `evaluation/datasets/*.json`. You can add more from the console, from a real lead, or
from a memory item. Temporary fixtures are deleted when a run finishes, and nothing is ever sent.

## Judge

`evaluation/judge.py` scores each email on its own against anchored 1–5 criteria.

- **Validated answers:** code checks every answer. Scores are clamped, an answer with a missing
  criterion is retried once, and quotes not found in the email are dropped.
- **Groundedness cap:** the score is capped when the rules found an unverified statistic.
- **Judge model:** set `EVAL_JUDGE_MODEL` to a model from a different family than the writer. If it is
  blank, the writer judges itself, and the UI flags that.
- **Calibration:** you rate a sample of emails yourself. Agreement statistics show how far the judge
  can be trusted.

## Runs and comparison

Every run records what produced it:

- the generator model
- the judge model
- a hash of the writer code
- a hash of the approved lessons

You can mark a run as the baseline and compare any two runs. `evaluation/metrics.py` computes
bootstrap confidence intervals in plain Python. It uses a fixed seed (42) and 2000 resamples, so the
same results always give the same interval.

Limits: `EVAL_DAILY_RUN_CAP`, `EVAL_MAX_WRITER_CASES`, `EVAL_CONCURRENCY`.

## Lessons

`evaluation/lessons.py` suggests writing lessons from writer runs and loss reports. Each lesson comes
with its evidence. After a person approves a lesson, it is added to the writer's playbook context.
