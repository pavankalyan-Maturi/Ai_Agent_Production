"""The agent as a service (Phase 9.5, ADR 016)."""

import os

# The A2A SDK reads this once, at import. Its spans (one per queue operation) bury ours and record
# exception texts, which can echo the question.
os.environ.setdefault("OTEL_INSTRUMENTATION_A2A_SDK_ENABLED", "false")
