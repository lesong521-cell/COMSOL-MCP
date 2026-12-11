# comsol-mcp

<!-- mcp-name: io.github.lesong521-cell/comsol-mcp -->

Build, solve, and inspect COMSOL Multiphysics models from Codex, Claude Code, Claude Desktop, Cursor, or OpenCode. Try the complete workflow without COMSOL using the Mock backend (`uvx comsol-mcp serve --backend mock` or Docker `ghcr.io/lesong521-cell/comsol-mcp`), inspect `.mph` archives offline (`comsol-mcp inspect model.mph`), or attach to a live COMSOL Desktop session (`--comsol-port 2036`).

```bash
python -m pip install comsol-mcp
comsol-mcp doctor --backend mock
codex mcp add comsol-mock -- uvx comsol-mcp serve --backend mock
```

On a workstation with a licensed COMSOL installation, install `comsol-mcp[comsol]` and run `comsol-mcp doctor --check-live`.

On Windows with COMSOL 6.4.0.293, 15 of 16 live cases met their stated tolerances across heat conduction, electrostatics, cantilever bending, and thermal expansion. The coarsest cantilever mesh had a 3.44% tip-displacement error against a 3% tolerance.

[GitHub and demo](https://github.com/lesong521-cell/COMSOL-MCP) · [中文文档](https://github.com/lesong521-cell/COMSOL-MCP/blob/main/README_ZH.md) · [Live verification and reproducible results](https://github.com/lesong521-cell/COMSOL-MCP/blob/main/docs/verification/comsol-64-windows.md)
