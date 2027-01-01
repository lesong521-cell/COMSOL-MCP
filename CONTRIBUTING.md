# Contributing to `comsol-mcp`

Thank you for helping improve `comsol-mcp`!

## Development Setup

```bash
git clone https://github.com/lesong521-cell/COMSOL-MCP.git comsol-mcp
cd comsol-mcp
python -m pip install -e ".[dev]"
```

If you have a local COMSOL Multiphysics installation (6.1–6.4):

```bash
python -m pip install -e ".[comsol,dev]"
```

## Running Tests & Linters

Offline unit and mock MCP integration tests run without a COMSOL license:

```bash
ruff check src tests examples
mypy src
pytest tests/unit tests/integration_mock -v
```

If you have COMSOL Multiphysics 6.4 installed locally, you can also run live verification tests:

```bash
pytest -m live_comsol tests/integration_live -v
```

## Adding Verified COMSOL Tags or Guardrails

1. Verify the exact Java API tag and property names against a real COMSOL session (`client-server` mode).
2. Add the tag or alias correction to `src/comsol_mcp/guardrails/registry.py`.
3. Add unit tests in `tests/unit/test_guardrails.py` and update `SPEC.md` if behavior differs across COMSOL versions.
4. Keep all CLI stdout and log messages ASCII-safe so Windows GBK consoles never raise `UnicodeEncodeError`.
