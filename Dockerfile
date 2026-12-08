# The remote MCP server: `mashu serve --http`, for agents that reach Mashu over HTTPS.
# Configuration comes from the environment; see "リモートから接続" in README.md.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_NO_DEV=1

COPY pyproject.toml uv.lock ./
COPY src ./src
COPY migrations ./migrations
RUN uv sync --locked --extra mcp

ENV PATH="/app/.venv/bin:$PATH" MASHU_AGENT=claude@cloud
EXPOSE 8080
CMD ["mashu", "serve", "--http", "--host", "0.0.0.0", "--port", "8080"]
