# prod-agent-platform master reference

Everything built in prod-agent-platform from Phase 0 to Phase 8: the architecture, every phase with its code and templates, each research technique and whether it replicated, the debugging stories, the decisions, an interview kit, a tutor for every tool in the stack, how it is all tested, and a drawer of reference facts. Every number comes from `docs/RESULTS.md` or a CI run; anything that never ran says NOT MEASURED or UNVERIFIED.

This folder is the markdown copy of the Claude Doc (https://claude.ai/artifact/Fdjy7gXbECCZ6V44tszgKz), written on 2026-11-29 at main `0d6328e` (after PR #27). Each file below is one tab of the doc; "tab" in the text means one of these files. Mermaid diagrams render on GitHub.

| File | What it holds |
|---|---|
| [01-start-here.md](01-start-here.md) | How to use it, the 30 s / 2 min / 10 min pitches, the numbers to memorise, a mind map, the phase timeline |
| [02-architecture.md](02-architecture.md) | Component diagram, chat and A2A sequences, the agent state machine, MCP and ingestion flows, tenancy, trust boundaries, observability, compose and EKS topology |
| [03-phases-0-4.md](03-phases-0-4.md) | Phases 0, 1A, 1B, 2A, 2B, 3A, 3B, 3C and 4: goal, what was built, key code, measured results, decision, what is unverified |
| [04-phases-5-8.md](04-phases-5-8.md) | Phases 5A, 5B, 6, 7 and 8 in the same template |
| [05-research-lab.md](05-research-lab.md) | 17 techniques, each with the paper's claim, our implementation, baseline vs result, and whether it replicated |
| [06-war-stories.md](06-war-stories.md) | Six stories to tell in a behavioural round, a catalogue of incidents by phase, twelve AWS burst problems, recurring patterns |
| [07-decisions.md](07-decisions.md) | ADR 001 to 014 condensed with alternatives and reversal conditions, every pin, pin changes, what was cut or challenged |
| [08-interview-kit.md](08-interview-kit.md) | 57 defense questions with answers, a system-design playbook with practice prompts, capacity math, failure modes, 10x and 100x, what I would change, cost and honesty ledgers, glossary, source index |
| [09-tech-stack.md](09-tech-stack.md) | Tech stack tutor: every tool in the project (36 cards in 12 layers) with what it is, key ideas, a code template, how we used it, why, results, gotchas and an exercise; a stack map, learning order, one request end to end, cheat sheet and self-test |
| [10-testing-and-ci.md](10-testing-and-ci.md) | Testing and CI: the nine testing layers, how a PR gets checked, every workflow, what each test folder proves, fakes and helpers, commands to run each check, eval and benchmark numbers, what is not tested |
| [11-reference-drawer.md](11-reference-drawer.md) | Reference drawer: endpoints and scopes, status codes, settings and env vars, ports and compose profiles, tables, metrics and spans, LLM routes, datasets and caches, repo map, scripts, configs, PR history, house rules, troubleshooting, open housekeeping |
| [12-input-to-output-flows.md](12-input-to-output-flows.md) | What it does: the 30-second answer, the data that was vectorized, every input, and 12 input-to-output flows with diagrams and the phase that built each |

The doc and this folder hold the same text. If you edit one, update the other.
