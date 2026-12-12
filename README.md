# comsol-mcp

Build, solve, and inspect **COMSOL Multiphysics** models from Codex, Claude Code, Claude Desktop, Cursor, or any MCP client. Run the same 18-tool workflow offline in Mock mode with zero COMSOL license, or connect to a licensed COMSOL workstation for live solves.

[![PyPI](https://img.shields.io/pypi/v/comsol-mcp.svg)](https://pypi.org/project/comsol-mcp/) [![CI on main](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml) [![COMSOL 6.4 benchmark](https://img.shields.io/badge/COMSOL-6.4%20verified-167a68)](#comsol-64-benchmark) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-316192)](pyproject.toml) [![MIT License](https://img.shields.io/badge/license-MIT-62449c)](LICENSE)

[Quick start](#quick-start) · [Live verification](#live-verification-results) · [Compatibility & roadmap](#comsol-version-compatibility--community) · [Releases](https://github.com/lesong521-cell/COMSOL-MCP/releases) · [中文文档](README_ZH.md)

**Listed on** [Official MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.lesong521-cell%2Fcomsol-mcp/versions/latest) · [Glama](https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp) · [getmcpindex](https://getmcpindex.com/s/io-github-lesong521-cell-comsol-mcp) · [MCP Radar](https://mcp.liqiwa.com/s/lesong521-cell--COMSOL-MCP.html)

[Independent stdio probe (mcpcost)](https://mcpcost.ulehla.dev/s/io.github.lesong521-cell/comsol-mcp) found 18 tools in PyPI v0.4.0.

![Joule heating at three voltages. The schematic shows the 2 V bar and the chart compares live COMSOL nodes with analytical profiles](docs/images/joule-heating.svg)

When the voltage doubles from **1 V to 2 V**, the peak temperature rise in this constant-conductivity bar quadruples from **12.5 K to 50.0 K**. Markers sample exported COMSOL 6.4.0.293 nodes. Lines show the analytical profiles. The wireframe is illustrative.

[Heating and flow results](docs/verification/multiphysics.md) · [Python / MCP benchmark](examples/08_joule_heating.py) · [Standalone Java benchmark](examples/java/README.md)

<details>
<summary>Watch the license-free Mock demo</summary>

![Animated Mock demo showing MCP connection, boundary selection, preflight, and temperature field export for 3D heat conduction](docs/images/mock-mcp-demo.gif)

*An independent Python client calls the MCP server over stdio. Mock mode produces synthetic results and runs without a COMSOL installation.*

</details>

## Live verification results

The current source passed **10 licensed regression tests** on Windows. See the [coupling checks](docs/verification/multiphysics.md) and [selection of results from different studies](docs/verification/field-results.md) for the additional checks.

In the [split-face silicon heat-conduction benchmark](docs/verification/field-results.md#split-chip-faces), correcting the boundary selection brought all **24,673 exported nodes** within **0.001 K** of the analytical solution. Both runs include downloadable nodal CSVs.

On Windows with COMSOL 6.4.0.293, the MCP client completed **16 live cases** across steady heat conduction, electrostatics, cantilever bending, and coupled thermal expansion. **15 met the stated tolerances.**

- The coarsest cantilever mesh exceeded the 3% tolerance with a 3.44% tip-displacement error. The finest mesh reduced that error to 0.67%.
- At a 100 K temperature difference, the aluminum bar's mean axial tip displacement was **115.069 µm** against a **115.000 µm** one-dimensional reference. Two fresh stdio runs and one local HTTP run produced byte-identical nodal CSVs.
- In a model with a stationary study and a frequency sweep, the server distinguished the static solution, 10 Hz and 20 Hz. The test also checks CSV export and reopening the model.

[Methods and figure](docs/verification/comsol-64-windows.md) · [All 16 cases (CSV)](docs/verification/cases.csv) · [Reproduction script](examples/05_live_verification_matrix.py)

## Quick start

### 1. Install and check the CLI

Install from [source on `main`](#comsol-version-compatibility--community) for study and dataset selection, the frequency-step fix, and the COMSOL version selector. These features landed after v0.4.0.

Try the offline Mock server immediately with `uvx` (no global install needed), or install from [PyPI](https://pypi.org/project/comsol-mcp/):

```bash
# Zero-install offline Mock server via uvx
uvx comsol-mcp serve --backend mock

# Or install via pip (offline Mock mode)
python -m pip install comsol-mcp
comsol-mcp doctor --backend mock

# On a licensed COMSOL workstation (installs mph + jpype1)
python -m pip install "comsol-mcp[comsol]"
comsol-mcp doctor --check-live

# Inspect any saved .mph archive offline (no COMSOL license required)
comsol-mcp inspect path/to/model.mph

# Or run the zero-Python Docker Mock image via GitHub Packages
docker run -i --rm ghcr.io/lesong521-cell/comsol-mcp:latest
```

<details>
<summary>Alternative: install from GitHub Releases wheel or from source</summary>

```bash
# GitHub Releases wheel
python -m pip install https://github.com/lesong521-cell/COMSOL-MCP/releases/download/v0.4.0/comsol_mcp-0.4.0-py3-none-any.whl

# From source and run the animated Mock demo locally
git clone https://github.com/lesong521-cell/COMSOL-MCP.git comsol-mcp
cd comsol-mcp
python -m pip install -e ".[dev]"
python examples/00_mock_mcp_demo.py
```

The demo writes a temperature PNG, nodal CSV, and an `mph` Python script to `outputs/mock-demo/`.

</details>

### 2. Connect to your MCP client

#### OpenAI Codex CLI

```bash
# Offline Mock
codex mcp add comsol-mock -- uvx comsol-mcp serve --backend mock

# Live, on a COMSOL workstation
codex mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

Or add to `~/.codex/config.toml` (see [integrations/codex/config.toml.example](integrations/codex/config.toml.example)):

```toml
[mcp_servers.comsol]
command = "comsol-mcp"
args = ["serve", "--session", "client-server", "--cores", "4"]
```

Pair with [integrations/codex/SKILL.md](integrations/codex/SKILL.md) to give Codex the recommended modeling sequence (`doctor -> create -> geom -> material -> physics -> boundary -> mesh -> preflight -> solve -> evaluate`).

#### Claude Code

```bash
# Offline Mock
claude mcp add comsol-mock -- uvx comsol-mcp serve --backend mock

# Live, on a COMSOL workstation
claude mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

See [integrations/claude-code/README.md](integrations/claude-code/README.md) for details.

<details>
<summary>Claude Desktop (<code>claude_desktop_config.json</code>)</summary>

Copy [integrations/claude-desktop/claude_desktop_config.json](integrations/claude-desktop/claude_desktop_config.json) into your Claude Desktop config:

```json
{
  "mcpServers": {
    "comsol-mock": {
      "command": "uvx",
      "args": ["comsol-mcp", "serve", "--backend", "mock"]
    },
    "comsol": {
      "command": "comsol-mcp",
      "args": ["serve", "--session", "client-server", "--cores", "4"]
    }
  }
}
```

</details>

<details>
<summary>Cursor / Cline / Cherry Studio (<code>mcp.json</code>)</summary>

Copy [integrations/cursor/mcp.json](integrations/cursor/mcp.json) to `.cursor/mcp.json` or `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "comsol-mock": {
      "command": "uvx",
      "args": ["comsol-mcp", "serve", "--backend", "mock"]
    },
    "comsol": {
      "command": "comsol-mcp",
      "args": ["serve", "--session", "client-server", "--cores", "4"]
    }
  }
}
```

</details>

<details>
<summary>OpenCode (<code>opencode.json</code>)</summary>

Copy [integrations/opencode/opencode.json](integrations/opencode/opencode.json) to your project root:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "comsol-mock": {
      "type": "local",
      "command": ["uvx", "comsol-mcp", "serve", "--backend", "mock"],
      "enabled": true
    }
  }
}
```

</details>

### 3. Try your first prompt

Once connected (either `comsol-mock` or live `comsol`), paste either prompt into your client:

- **Build & verify from scratch**:
  > Build a 100 × 20 × 20 mm aluminum bar in COMSOL, fix `x_min` at 300 K and heat `x_max` to 400 K, couple ThermalExpansion, run preflight and solve, then export temperature/displacement PNG slices and a standalone `mph` Python script.
- **Open an existing `.mph` model & sweep a parameter**:
  > Open my existing COMSOL model, sweep `T_hot` over `350, 400, 450, 500 K`, and report min/max/mean temperature for each point.

### 4. Live COMSOL Desktop GUI Sharing (`--comsol-port`)

Want to watch AI edits appear live inside COMSOL Desktop while running MCP tools? Start a COMSOL Server, attach COMSOL Desktop to it (`File -> Client Server -> Connect to Server`), and point `comsol-mcp` to the same port:

```bash
comsol mphserver -port 2036
comsol-mcp serve --comsol-port 2036 --cores 4
```

### 5. Remote Workstation Mode (`streamable-http` with Auth & Workspace Jail)

On the machine with COMSOL installed:

```bash
export COMSOL_MCP_AUTH_TOKEN="replace-with-strong-secret"
comsol-mcp serve --transport streamable-http --host 127.0.0.1 --port 8000 --cores 8 \
  --workspace-dir /path/to/simulations
```

Connect remotely through an HTTPS reverse proxy or an SSH tunnel. Non-loopback binds require a Bearer token by default. Each process serves a single trust domain, with models and jobs shared among authorized clients. [Security policy](SECURITY.md)

## What you can do

- **Find the right boundary before applying a load.** The spatial catalog reports face IDs, bounds, centroids, and labels such as `x_min`. Named selection creation reports the number of matched entities.
- **Build and solve with COMSOL 6.4 safeguards.** The server defaults to `client-server` for `HeatTransfer` and handles verified Java tags and JPype types. Call `model_preflight_check` explicitly before `study_solve`.
- **Check which solution you are reading.** Run `model_manage(action="inspect")` to list solution datasets. Pass the same `dataset_tag` and one-based `solution_index` to `field_evaluate` and `result_export`. [Worked example and limits](docs/verification/field-results.md)
- **Sweep existing models & share reproducible results.** Open `.mph` models, run parametric sweeps, keep automatic `.bak-*` backups on overwrites, attach SHA-256 provenance fingerprints to saved models/evaluations/exports, and export a runnable `mph` Python script, a nodal CSV, or a PNG field slice.

<a name="supported-multiphysics-gallery"></a>

## Illustrative gallery

![Illustrative 2x2 multiphysics gallery showing thermal TSV conduction, micro-electrode electrostatics, microchannel laminar flow, and acoustic resonator fields](docs/images/multiphysics-showcase.png)

![Illustrative 3D thermal surface and finite-element structural vibration mode shapes](docs/images/multiphysics-3d-modes.png)

*Illustrative field visualizations (generated via Python/SciPy PDE solvers) highlighting the multiphysics domains covered by `comsol-mcp` (`HeatTransfer`, `Electrostatics`, `LaminarFlow`, `PressureAcoustics`, and `SolidMechanics`). For live COMSOL 6.4.0.293 solver exports and verified numerical tolerances, see [COMSOL 6.4 benchmark](#comsol-64-benchmark) and [docs/verification/comsol-64-windows.md](docs/verification/comsol-64-windows.md).*

## COMSOL 6.4 benchmark

![COMSOL 6.4 simulation of an aluminum bar showing 300 to 400 K temperature and up to 118.139 micrometers of displacement](docs/images/comsol-thermal-expansion.png)

*COMSOL 6.4.0.293 results for a 100 × 20 × 20 mm aluminum bar. The panels show surface temperature and displacement magnitude on the undeformed geometry. Each field was exported at 15,191 points.*

A stationary heat-transfer and solid-mechanics solve couples a **300 K fixed end** at `x = 0` to a **400 K free end** at `x = 100 mm`. The spatial boundary catalog resolves both faces automatically.

| Quantity | Live result |
| --- | ---: |
| Calculated temperature range | 300.000–399.993 K |
| Maximum displacement magnitude, `solid.disp` | 118.139 µm |

The 1D reference for axial free expansion is 115.000 µm, using the mean temperature rise of 50 K. The 3D maximum above measures displacement magnitude.

[Original temperature slice](docs/images/coupled_temperature.png) · [Original displacement slice](docs/images/coupled_displacement.png) · [Benchmark source](examples/04_coupled_thermal_expansion_3d.py)

```bash
python examples/04_coupled_thermal_expansion_3d.py --live --output-dir outputs/bench04
```

More runnable examples:
- [3D heat conduction](examples/01_heat_conduction_3d.py)
- [Cantilever bending](examples/02_cantilever_beam_3d.py)
- [Parallel-plate electrostatics](examples/03_parallel_plate_capacitor_3d.py)
- [Existing model parametric sweep (CSV + curve plot)](examples/06_parametric_sweep.py)
- [Split-face silicon chip conduction control](examples/07_chip_tsv_thermal.py) · [Before and after nodal data](docs/verification/field-results.md#split-chip-faces)

## 18 MCP Tools Overview

| Category | Tools |
| :--- | :--- |
| **Diagnostics & Model** | `comsol_doctor`, `model_create`, `model_manage` (`open`/`save`/`close`/`list`/`inspect`/`inspect_file`/`export_script`/`export_java`) |
| **Parameters & Geometry** | `param_set`, `geom_add_primitive`, `geom_operation`, `geom_build` |
| **Physics & Materials** | `selection_create`, `material_define` (12 built-in presets), `physics_add`, `boundary_add`, `multiphysics_add` |
| **Mesh & Solve** | `mesh_build`, `model_preflight_check`, `study_solve` (sync/async), `job_status` |
| **Post-Processing** | `field_evaluate` (nodal statistics and nearest-node probes), `result_export` (PNG slice or CSV). Both accept a dataset and inner solution index. |

### MCP Resources & Prompts
- `comsol://api/capabilities` — Release selectors, coupling bindings and benchmark coverage.
- `comsol://api/verified-tags/6.4` — Legacy API tag registry with version notes.
- `comsol://guides/live-gui-session` — Guide for sharing a live COMSOL Desktop GUI session (`--comsol-port`).
- `comsol://knowledge/physics-guides` — Quick setup recipes for Heat Transfer, Solid Mechanics, Thermal Expansion, Electrostatics, Laminar Flow, Acoustics, and PDEs.
- `comsol://knowledge/troubleshooting` — Top COMSOL 6.4 / MPh / JPype failure modes and exact fixes.
- `comsol://knowledge/best-practices` — Verification-first simulation checklist.
- `comsol://model/{model_id}/tree` — Live structured model tree JSON.
- `comsol://model/{model_id}/script` — Live standalone Python (`mph`) script.
- `guided_simulation_workflow` / `troubleshoot_comsol_issue` — Guided modeling and diagnostic prompts.

## COMSOL Version Compatibility & Community

The current source accepts `6.1`, `6.2`, `6.3`, `6.4` or `auto` in `doctor`, `serve` and the verification scripts. The CLI overrides `COMSOL_MCP_COMSOL_VERSION`. Start a new process to switch versions. A missing or mismatched requested release is an error.

| Version or workflow | Evidence |
| --- | --- |
| 6.1, 6.2, 6.3 | Offline startup, mismatch and Mock workflow checks. Live solves pending |
| 6.4.0.293 on Windows | Live conduction, electrostatics, mechanics, thermal expansion, Joule heating and nonisothermal flow. See each benchmark for its criteria |
| Acoustic–structure coupling | Node and binding checks only. The single-domain test had an empty selection |

Run these commands from the source checkout. The published 0.4.0 package predates these features.

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
comsol-mcp serve --comsol-version 6.4 --session client-server
```

Substitute the installed release or use `auto` for MPh discovery. Check licensed modules and save older models to new paths. Use `model_manage(action="export_java", model_id=..., path="Bar2V.java")` for native Java source from a live model. Review local paths and history before sharing.

[Reproduction and limits](docs/verification/multiphysics.md) · [Related projects (Chinese)](docs/research/comsol-projects.zh.md)

- [v0.3.0 Release Announcement & Live Benchmark Summary](https://github.com/lesong521-cell/COMSOL-MCP/discussions/1)
- [COMSOL 6.0–6.4 Compatibility Check-In & Physics Roadmap](https://github.com/lesong521-cell/COMSOL-MCP/discussions/2)

## Tests

```bash
# Offline unit + full 18-tool Mock E2E tests (runs in GitHub Actions CI)
pytest tests/unit tests/integration_mock -v

# Live COMSOL 6.4 E2E tests (Heat Transfer, Solid Mechanics, Electrostatics, Coupled Thermal Expansion)
pytest -m live_comsol tests/integration_live -v
```

For the end-to-end numerical verification matrix, run the following with the live dependencies
installed. It starts a fresh stdio server and saves the analytical comparisons, solver and MCP
records, nodal CSVs, and representative COMSOL models in a new output directory.

```bash
python examples/05_live_verification_matrix.py --output-dir outputs/live-verification
```

The matrix includes a deliberately coarse beam mesh and reports each case against its tolerance.
It exits with a nonzero status if any case misses its tolerance. Use `--case` to repeat a selected
case in a fresh session.

---

## Citation & License

<img src="docs/images/canva-joule.png" align="right" width="180" alt="Conceptual electrothermal illustration generated in Canva">

If `comsol-mcp` helps your research, use GitHub's **Cite this repository** button (backed by [CITATION.cff](CITATION.cff)).

MIT License — see [LICENSE](LICENSE).
