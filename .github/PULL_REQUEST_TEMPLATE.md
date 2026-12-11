## Summary

## Checklist
- [ ] `ruff check src tests examples` passes with 0 errors
- [ ] `mypy src` passes with 0 errors
- [ ] `pytest tests/unit tests/integration_mock -v` passes
- [ ] If touching `LiveBackend` or COMSOL 6.x tags, verified with `pytest -m live_comsol tests/integration_live -v`
- [ ] All CLI output remains ASCII-safe on Windows GBK consoles
