# Handoff

## Latest: Phase 10.1, AgentCore comparison ready to run (2026-12-25, branch claude/project-thread-06qjk3, ADR 017)
- Done: the agent service can be frozen and copied by AgentCore (no open socket after start-up, trace ids
  from the kernel, `/ping`, purge can be off). `deploy/agentcore` (image, box script),
  `deploy/terraform/agentcore`, `scripts/agentcore.py`, `scripts/bench_agentcore.py`, up and destroy scripts.
- Verified here: unit and integration tests; the box flow in the real container (without the Debian
  upgrade layer and without the embedding model, both blocked here); `terraform validate`; the
  create request against the AWS API model in botocore 1.44.23.
- NOT run: anything on AWS. UNVERIFIED: that AgentCore forwards the `A2A-Version` header, the
  CloudWatch usage dimensions, the image with the embedding model baked in.
- Next step: the user approves about $1 and runs docs/runbooks/agentcore.md, then RESULTS and ADR 017 get
  the numbers and the decision.
- Open: per-process limits, the audit log and metrics need shared stores before AgentCore could be used
  for real (ADR 017 table). Phase 9.5 open items (1) and (2) still stand.
- Versions: boto3 and botocore 1.44.12 -> 1.44.23 in uv.lock (inside the SPEC pin). No other pin changed.

## Previous: Phase 9.5, the agent as a service (2026-12-25, branch claude/project-thread-bpl214, ADR 016)
- Done: `apps/agent/main.py` (port 8003, compose service `agent`) runs the graph with guardrails,
  governance, LiteLLM, per-caller limits, Postgres checkpoints and live scoring behind A2A. Tasks are in
  Postgres (`agent_a2a/store.py`). Any replica continues a killed run when the client resends the task
  id. New alias `agent-research` (Haiku with the eval settings) and `mock-agent`. The Helm chart has
  `agent.enabled` (off by default; needs `PAP_A2A_SIGNING_KEY` in the pap-app secret).
- Verified here: unit and integration tests through a real PgBouncer, including SIGKILL mid-run and
  SIGTERM; LiteLLM 1.110.0 sends `thinking: disabled` and `effort: low` to a fake Anthropic endpoint;
  helm lint and kubeconform. The Keycloak and compose path runs only in CI (`scripts/agent_smoke.sh`).
- NOT run: a paid model through the service, the agent pods on any cluster.
- Open: (1) no automatic restart of orphaned runs, the client must resend; (2) audit log is per pod;
  (3) open items 2 to 4 of Phase 9 below still stand.
- Next step: the Bedrock AgentCore comparison.
- Versions: new `sqlalchemy[asyncio]>=2.0.40,<2.1`. No other pin changed.

## Previous: Phase 9, online evals (2026-12-25, PR #32, ADR 015)
- Done: `agent/quality.py` scores each finished A2A run (free failure tags on all, a sampled Haiku
  judge on a background thread with queue and daily USD caps). Verdicts are content-free spans under a
  new `invoke_agent` root span plus Prometheus counters. Alert rules in
  `deploy/compose/prometheus/rules/quality.yml` (promtool tests run in compose-smoke).
  `python -m evals.online.report --tenant X` prints failure clusters from Langfuse.
  `evals/online/calibrate.py` runs in eval-gate, report-only. `evals/online/drift.py` picks the rule.
- Result: the judge without a gold answer reaches kappa 0.33, below the 0.6 bar. Trend alert only.
- Open: (1) no deployed service runs the agent, so nothing scores real traffic yet; build one entrypoint
  that passes `quality=QualityMonitor(...)` to `build_a2a_app` and scrape it. (2) `pip-audit` ignores
  four orjson 3.13.0 advisories (PYSEC-2026-4403 to 4406, no fixed release on 2026-12-25; owner's
  decision). Remove the ignores in security.yml once a fixed orjson is locked. (3) The Phase 6 gate compares
  human labels with answers that may have been re-sampled; it should skip labels whose answer changed.
  (4) Replace the 0.176 baseline after the first healthy weeks of traffic.
- Next step: the agent service (P9.5), then the AgentCore comparison.
- Versions: no new dependency, no pin changed.

## Previous: input-to-output flows chapter + README rewrite, docs only (2026-11-30)
- New `docs/master-reference/12-input-to-output-flows.md`: the 30-second "what does it do" answer,
  the "is it just assembled pieces?" answer, the data that was vectorized (SciFact 1,500 abstracts,
  HotpotQA 991 paragraphs, 40 injected docs, 163 synthetic tools; FiQA/MuSiQue in SPEC but unused),
  every input, and 12 flows (F1 ingest ... F12 AWS) with 10 Mermaid diagrams and the phase behind each, plus a say-it-aloud paragraph per flow naming the real tech at each hop.
  Same content as the artifact https://claude.ai/artifact/X7BQU3KkPvFJMe7bUxtR4o.
- Root README rewritten to lead with the problem, inputs/data and main flow; phase table, governance,
  MCP, A2A and run sections kept. Master-reference index lists chapter 12.
- Gaps stated in the docs (not fixed): ingestion takes UTF-8 text only (no PDF parsing);
  `/v1/chat/stream` does not retrieve (RAG answers come from the agent and MCP search); no public
  endpoint starts an `operator` run (A2A pins `researcher`), so HITL approval runs in-process only.
- Verified: facts read from code, ADRs and RESULTS; all 10 diagrams render (mermaid 10.9.1, headless
  Chromium); no horizontal scroll at 390 px; gate green. No code changed. Product framing lines are
  marked (synthesis).
- Not yet added as a tab of the Claude Doc master reference; do that if the user wants both in sync.

## Previous: testing and reference tabs, docs only (2026-11-30)
- New `docs/master-reference/10-testing-and-ci.md` and `11-reference-drawer.md`, also tabs 10
  "Testing and CI" and 11 "Reference drawer" of the Claude Doc
  https://claude.ai/artifact/Fdjy7gXbECCZ6V44tszgKz. README and Start here rows added.
- Tab 10: nine testing layers, the PR check flow, one card per workflow (triggers, jobs, commands,
  secrets, timeouts, caches, caps), what each test folder proves, fakes, local commands, eval and
  benchmark headlines from RESULTS, what is not tested. Tab 11: endpoints, scopes, status codes,
  settings, env and secrets, ports and profiles, tables, metrics and spans, LLM routes, datasets and
  caches, repo map, scripts, configs, docs map, PR history, house rules, troubleshooting, housekeeping.
- Verified: facts read from the code, workflows and RESULTS; both Mermaid blocks render
  (mermaid-cli 11.4.2); gate green. The local commands in tab 10 were not run as written
  (UNVERIFIED), except the gate. No code changed.
- Root README phase table refreshed: all phases done, PR numbers, one headline number each, and a
  pointer to docs/master-reference/.
- Found while writing (not fixed, out of scope): `docs/TASKS.md` statuses are stale (merged work
  still says REVIEW); the pre-commit mypy hook checks 3 packages vs 9 in CI; no coverage tool.
- If the doc or this folder is edited, update the other.

## Previous: tech stack tutor tab, docs only (2026-11-29)
- New `docs/master-reference/09-tech-stack.md`, also tab 9 "Tech stack tutor" of the Claude Doc
  https://claude.ai/artifact/Fdjy7gXbECCZ6V44tszgKz. 36 cards in 12 layers (uv to PGO), each with what
  it is, key ideas, a code template, how we used it (file:line), why, results, gotchas and an exercise;
  plus a stack map, learning order, one request end to end, cheat sheet, self-test and doc pointers.
  README row added.
- Templates marked (repo) are copied or trimmed from code that runs in CI; (sketch) ones follow the
  same APIs but were not run as written (UNVERIFIED). Versions from `uv.lock`, compose and SPEC pins.
  Claude API thinking/effort notes per model come from the API docs on 2026-11-29, not measured here.
- Verified: both Mermaid blocks render (mermaid-cli 11.4.2); Python blocks ruff-formatted (diff was
  line wrapping only); gate green. Exercises in the cards were not run. No code changed.
- If the doc or this folder is edited, update the other.

## Previous: master reference for interviews, docs only (2026-11-29)
- `docs/master-reference/` (README + 8 chapters, about 30k words) is the markdown copy of the
  Claude Doc https://claude.ai/artifact/Fdjy7gXbECCZ6V44tszgKz: pitches and numbers, architecture
  diagrams, every phase with code, a research lab (17 techniques, replicated or not), war stories,
  ADRs condensed with pins, and an interview kit (57 Q&As, design playbook, capacity math,
  failure modes, cost and honesty ledgers).
- Sources: RESULTS, ADRs 001-014, SPEC, TASKS, COSTS, runbooks, commit messages, code. Code blocks
  are copied from the repo (some trimmed). Paper claims are summarised, not re-checked against the
  papers. Interview answers and capacity math are labelled synthesis / ESTIMATE.
- Mermaid blocks validated with mermaid-cli 11.4.2. No code changed.
- If the doc or this folder is edited, update the other.

## Previous: P8.3 done, AWS burst ran on EKS (2026-11-28)
- All drills passed on real EKS: KEDA 2->6->2, pod-kill 0.24% failures / p95 430 ms, restore
  `marker_found: 1` (RTO 429 s inflated by an IRSA retry gap, ~60 s clean). Teardown verified
  empty. Table in RESULTS "Phase 8.3"; raw Locust CSVs + drill JSON in `deploy/results/p8.3/`. Live-run fixes merged in PR #25.
- AWS bill: $0.64 month-to-date as of 2026-11-29 (may lag ~24 h); in RESULTS "Phase 8.3".
- Follow-ups: preStop drain + ALB readiness gate (chaos 502s), maxReplicas/node sizing, RTO
  re-measure on a clean run.

## Previous: P8.3 live-run fix, pods failed runAsNonRoot (2026-11-28)
- On the user's EKS run, api + mock-llm pods hit CreateContainerConfigError: `runAsNonRoot` with
  the image's named `USER app`. Chart now sets `runAsUser/runAsGroup: 999` (the existing image's
  uid); Dockerfile pins `--uid 999`. Runbook: don't kubectl-patch under Argo selfHeal; ECR tags
  are immutable. Also `PAP_ENV: burst` failed Settings validation (Literal) and
  crashed the api; now `staging`. 2 tests.
- Later in the run: Chaos Mesh webhook Forbidden under EKS access entries (`dashboard.securityMode=false`
  in burst_up.sh); restore drill raced PGO's Job creation (now polls); stanza-create exit 31 because
  only the pgBackRest SAs had the IRSA role, so the role annotation moved to PostgresCluster
  `spec.metadata` (instance SA too). That last fix is UNVERIFIED until the drill passes. Verified: tests/infra green. Pods Ready on EKS: UNVERIFIED until the user confirms.

## Previous: P8.3 prep, AWS burst walkthrough + runbook fixes (nothing run on AWS)
- `scripts/burst_preflight.sh` (free, read-only AWS calls): tool pins (terraform 1.13.x is
  required by `~> 1.13.0`), env vars, not-root, EKS version in standard support, EC2 vCPU quota
  >= 4, CRLF check. `burst_up.sh` runs it first; both scripts set `AWS_PAGER=""` (CLI v2 pager
  would hang them).
- Runbook: one `~/pap-burst.env` sourced in every terminal (a second terminal without it made
  Locust sign with its fallback secret -> all 401s), `LOAD_JWT_SECRET` moved into it, WSL2 setup
  and exact Linux installs, `docker build --platform linux/amd64`, Free plan credits note,
  k3s path marked not scripted end to end (no registry, no pgBackRest S3/role, no up script).
- `.gitattributes`: `*.sh eol=lf` for Windows checkouts. 2 new tests.
- Verified here: gate green (190 passed). NOT run: preflight against real AWS, anything on AWS.
- Next: user follows the walkthrough (EKS path) and pastes evidence (P8.3).

## Previous: P7.3 GPU numbers recorded (2026-11-28)
- The user ran `serving/run_all.sh` on a RunPod L40S. All 4 arms ran with 0 errors. Raw files are in
  `serving/results/` (force-added: the folder is gitignored). The table is in RESULTS "Phase 7.3" and ADR 013 is updated.
- Headline: prefix caching gives 8.9x tok/s at c=32; EAGLE-3 halves TPOT at c=1 and, unexpectedly,
  still helps at c=32 (+28%). Recommended default: prefix+eagle3.
- Open: LiteLLM-hop bench (runbook step 4) and a decode-heavy workload are NOT MEASURED.
  Phase 7 is otherwise done.

## Previous: runbook fixes from the first real RunPod run (2026-11-28)
- The user hit two gaps on the L40S: exports made before `tmux new` are lost inside tmux, and
  `pip install vllm` was not on PATH after `uv sync`, so all four arms "did not run".
- Runbook step 2 now starts tmux first and exports inside it; vLLM goes into its own venv
  (`/opt/vllm`) so `uv run` never re-syncs it. `serve.sh` finds `/opt/vllm/bin/vllm` (or
  `VLLM_BIN`); `run_all.sh` checks HF_TOKEN + vllm up front, prints a dead arm's log tail,
  and runs the bench with `uv run --no-sync`.
- Verified here: gate green, 189 passed (1 new preflight test). GPU path UNVERIFIED by me;
  the user's run is in progress.

## Previous: Phase 8 (P8.1-P8.3 code) AWS burst as code + runbook, nothing applied
- `deploy/terraform/eks`: VPC (public subnets, no NAT), EKS 1.34 standard support, spot node group
  (1 AZ), EBS CSI + core add-ons, IRSA (EBS CSI, LBC, pgBackRest), S3 pgBackRest repo, ECR,
  Secrets Manager container, AWS Budget. `deploy/terraform/k3s`: one spot EC2 k3s node, 10 h
  self-terminate.
- `deploy/helm/pap`: api (probes, PDB, non-root), mock LLM, Redis, KEDA ScaledObject (CPU),
  ALB Ingress (EKS values), Crunchy PGO PostgresCluster (pgvector, PgBouncer, pgBackRest on S3).
- `deploy/argocd/application.yaml`, `deploy/chaos/pod-kill.yaml`, `deploy/pgbackrest/`
  (restore cluster + `restore_drill.sh` writing RTO JSON).
- `scripts/burst_up.sh`, `scripts/burst_destroy.sh` (ALB/EBS first, terraform destroy, leftover and
  bill check), `scripts/check_manifests.sh`; CI `infra.yml` (fmt, validate, tflint, helm lint,
  kubeconform). Runbook `docs/runbooks/aws-burst.md` with cost estimate and cost-guard checklist.
  ADR 014, SPEC pin rows.
- Verified here: terraform fmt/validate + tflint clean (both modules), helm lint/template,
  kubeconform -strict 26/26 resources, bash -n, gate green (see PR). NOT run: anything on AWS.
- Next: when there is budget, user runs docs/runbooks/aws-burst.md and pastes evidence (P8.3).

## Previous: P7.2 runbook fix (before the first GPU run)
- `serving/serve.sh`: dropped `--disable-log-requests` (removed in vLLM 0.34, checked against
  v0.34.0 `arg_utils.py`; every arm would have failed at startup). Runs `vllm serve` natively when
  there is no Docker (RunPod pods are containers), `VLLM_RUNNER=docker|native` to force.
- `serving/run_all.sh`: the four-arm loop as one script; a dead or slow-to-start arm is written as
  `did_not_run` instead of hanging the old `until curl` loop. Runbook step 1-3 updated.
- Verified here: gate green, 180 passed (2 new tests with a fake `vllm`). Happy path of
  `run_all.sh` against a real server: UNVERIFIED (needs the GPU).
- Next: user runs docs/runbooks/vllm.md on an L40S (P7.3).

## Done
- Phases 0-6 and Phase 4 follow-ups merged (PR #1-#18).
- Phase 7 P7.1 + P7.2 (this PR):
  - `serving/vllm.env` + `serving/serve.sh`: vLLM 0.34.0 docker launch, 4 arms
    (baseline / prefix / eagle3 / prefix+eagle3), Llama-3.1-8B-Instruct served as `local-llm`.
  - `serving/bench.py`: streaming TTFT p50/p95, TPOT p50, output tok/s at concurrency 1/8/32,
    shared ~1.8k-token system prompt; JSON out. Works direct or through LiteLLM.
  - `gateway/litellm.yaml`: `local-vllm` -> `hosted_vllm/local-llm`, env base/key, fallback to
    `agent-fast`. Compose defaults `VLLM_API_BASE` to the mock; compose smoke calls `local-vllm`.
  - `docs/runbooks/vllm.md` (rent, run, collect, teardown, cost estimate), ADR 013.
  - `serving` added to mypy in the gate (CLAUDE.md, ci.yml) and to wheel packages.

## Verified here
- Gate green: ruff, format, mypy (incl. serving), pytest 178 passed (5 new in tests/serving:
  bench against the mock, error counting, TPOT math, LiteLLM entry, SPEC pin).
- `docker compose --profile core config`, `bash -n serving/serve.sh`.

## Not verified
- Anything on a GPU: vLLM 0.34 flags, EAGLE-3 draft head compatibility, all numbers. NOT MEASURED.
- LiteLLM `hosted_vllm` route: only the compose-smoke CI step exercises it (litellm not installed
  in the dev env).
- RunPod prices in the runbook are estimates.

## Open
- P8.3 (human): AWS burst run + evidence; needs ~$2-5 of AWS.
- P7.3 (human): follow docs/runbooks/vllm.md, commit serving/results, fill RESULTS.md table.
- Carried over: evals use AnthropicModel directly (opt-in GatewayModel); approvals API approver
  from body + untenanted pending approvals (ADR 009, library <0.3); gate covers agent eval only.

## Next step
Phases 1-8 have code. Human-run items left: P7.3 (GPU) and P8.3 (AWS), both waiting on budget.

## Versions pinned
Phase 8 (ADR 014): Terraform 1.13.4, aws provider 6.20.0, EKS 1.34, k3s v1.34.1+k3s1, LBC 3.2.0,
metrics-server 3.13.0, KEDA 2.18.1, Argo CD chart 9.1.0, Chaos Mesh 2.7.3, PGO 5.8.2 (UNVERIFIED).
vLLM 0.34.0 image `vllm/vllm-openai:v0.34.0`, model Llama-3.1-8B-Instruct, draft
`yuhuili/EAGLE3-LLaMA3.1-Instruct-8B` (ADR 013, SPEC row). Others unchanged.
