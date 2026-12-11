FROM python:3.12-slim

LABEL org.opencontainers.image.source="https://github.com/lesong521-cell/COMSOL-MCP"
LABEL org.opencontainers.image.description="Verification-first COMSOL Multiphysics MCP server with offline Mock mode and .mph archive inspector"
LABEL org.opencontainers.image.licenses="MIT"

WORKDIR /app

COPY pyproject.toml LICENSE README.md ./
COPY docs ./docs
COPY src ./src

RUN python -m pip install --no-cache-dir --upgrade pip \
    && python -m pip install --no-cache-dir .

ENTRYPOINT ["comsol-mcp"]
CMD ["serve", "--backend", "mock", "--transport", "stdio"]
