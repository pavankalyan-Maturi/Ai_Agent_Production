# ADR 015: Score live runs in process, alert on a simulated threshold (Phase 9)

Status: proposed. Date: 2026-12-25.

## Context
The eval gate (ADR 012) protects a PR on 100 fixed questions. It cannot see live traffic: new
topics, stale documents, a changed provider model. Two facts shape the design. Traces hold no
content (rule 8; the collector deletes it), so nothing that reads traces later can judge an
answer. And live questions have no gold answer, so the calibrated offline judge does not apply.

## Decision
1. **Score in the process that ran the agent** (`agent/quality.py`), while the transcript is in
   memory. Only tag names, a label and a score leave it.
2. **Free tags on every run**: budget stop, policy stop, repeated call, tool error or denial, no
   evidence, no citation, citation of a document never retrieved.
3. **A sampled judge without a gold answer**: does the evidence support the answer, and does it
   answer the question? Sampling hashes the run id, so a retried run gets the same decision on
   every replica. Retrieved text is wrapped as data and cannot close its own tag.
4. **The judge cannot hurt the run**: one background thread, a bounded queue that drops when full,
   a daily USD cap, and every error caught and counted (`pap_online_judge_skipped_total`).
5. **Verdicts are spans in the run's trace** (`evaluate support`, `gen_ai.evaluation.*`) under a new
   `invoke_agent` root span, and Prometheus counters without a tenant label.
6. **Drift alert: Wilson lower bound above baseline, z = 3.29, at least 30 judged runs, 24 h
   window.** Picked by simulation (`evals/online/drift.py`), because a rolling window is tested
   again and again. A second alert fires when runs arrive but none is judged.
7. **The drift alert opens a ticket and never blocks or pages.** Measured against the gold-aware
   judge, the online judge reaches kappa 0.33 (precision 0.53, recall 0.41), below the 0.6 bar of
   ADR 012. It is a trend signal, not a per-answer verdict. The rule compares the judge with its own
   healthy rate (0.176), so a steady bias cancels.
8. **Clusters are tag sets plus the verdict** (`evals/online/report.py`), per tenant.

## Alternatives
- *Langfuse managed evaluators, or a batch job over traces*: both need prompts and answers stored
  in the trace. That gives up rule 8 to save about 200 lines.
- *Store content in a separate encrypted table and judge later*: allows re-judging with a new
  prompt, and is the next step if that is needed. It adds a retention and deletion duty now.
- *Judge inline*: adds a model call of latency to every sampled user request.
- *Celery task for the judge*: durable, but puts user text on RabbitMQ. A lost verdict is cheap.
- *Fixed margin (rate > baseline + 0.10)*: the simulation shows more false alarms and slower
  detection of the smaller shift than the chosen bound.
- *Embedding clusters*: need text. Revisit with the content table above.
- *Alertmanager*: no receiver exists to route to, so the rules stop at Prometheus for now.

## Tradeoffs
- Verdicts are lost when a pod dies, and a run cannot be re-judged later.
- The daily cap and the queue are per process: N replicas can spend N times the cap.
- The baseline in the rule (0.176) comes from the eval set. It has to be replaced with the rate
  seen in the first healthy weeks of real traffic.
- The judge checks support, not truth. An answer that follows wrong or incomplete evidence passes.
  Several disagreements with the gold-aware judge are of this kind, and no prompt fixes them.
- A noisy judge is slow: if wrong answers double, the median alert needs about 255 judged runs. A
  perfect judge would need about 83. At 10% sampling that is about 2,550 runs against 830.
- The window is 24 hours, the simulation counts 200 judged runs. At other volumes the false alarm
  rate and the delay differ.

## Revisit when
- (Update: ADR 016 adds that service.) The agent serves traffic. Nothing in compose or Helm runs the A2A app today, so no Prometheus
  target exports these counters yet; the path is proven by compose-smoke with scripted runs.
- A stronger judge model or a few hundred fresh human labels lift kappa to 0.6. Then page on it.

## Pins
No new dependency. `gen_ai.evaluation.*` names from the pinned semconv 0.66b2 (Development status).
