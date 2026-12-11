# Using comsol-mcp with Claude Code

## 1. Add the MCP server

### Offline Mock Mode (no COMSOL license required)

```bash
claude mcp add comsol-mock -- uvx comsol-mcp serve --backend mock
```

Or if installed via `pip install comsol-mcp`:

```bash
claude mcp add comsol-mock -- comsol-mcp serve --backend mock
```

### Live COMSOL Workstation Mode

First install live dependencies (`pip install "comsol-mcp[comsol]"`), verify with `comsol-mcp doctor --check-live`, then register:

```bash
claude mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

Verify registration:

```bash
claude mcp list
```

## 2. First Prompts to Try

1. **3D Thermal Expansion Benchmark**:
   > Build a 100 × 20 × 20 mm aluminum bar in COMSOL, fix x = 0 at 300 K and heat x = 100 mm to 400 K, couple thermal expansion, run preflight and solve, then export temperature/displacement PNGs and a standalone `mph` Python script.

2. **Existing Model Parametric Sweep**:
   > Open `baseline_heat3d.mph`, sweep `T_hot` across `350, 400, 450, 500 K`, and report the min/max/mean temperature for each point.
