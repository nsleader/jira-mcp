# Shared HTTP server. Tokens come per request (X-Jira-Token); only the
# instance URLs and the service key are configured here.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH" \
    JIRA_MCP_TRANSPORT=http \
    JIRA_MCP_HOST=0.0.0.0 \
    JIRA_MCP_PORT=8000
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
USER nobody
ENTRYPOINT ["jira-mcp"]
