# The agent service for AgentCore Runtime and for the self-hosted arm of the comparison (ADR 017).
# AgentCore cannot override a container's command, so the agent needs its own image. The embedding
# model is baked in: the agent's subnets need no route to a model hub.
ARG BASE=pap-api:dev
FROM ${BASE}
ARG BAKE_MODEL=1
ENV FASTEMBED_CACHE_PATH=/opt/fastembed PAP_SENTINEL_AUDIT_DB=/tmp/sentinel/audit.db PAP_SERVICE_NAME=pap-agent
USER root
RUN mkdir /opt/fastembed && chown app:app /opt/fastembed
USER app
RUN [ "$BAKE_MODEL" = 0 ] || python -c "from retrieval.embedding import FastEmbedEmbedder; FastEmbedEmbedder()"
ENV HF_HUB_OFFLINE=1
EXPOSE 8003
HEALTHCHECK --interval=10s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8003/ping', timeout=2)" || exit 1
CMD ["uvicorn", "--factory", "apps.agent.main:create_app", "--host", "0.0.0.0", "--port", "8003", "--timeout-graceful-shutdown", "130"]
