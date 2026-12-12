<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-banner-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/hero-banner-light.svg">
  <img alt="comsol-mcp — Verification-First COMSOL Multiphysics MCP Server" src="docs/images/hero-banner-dark.svg" width="100%">
</picture>

<p>
  <strong>Build, verify, solve, and export reproducible COMSOL Multiphysics® models from Codex, Claude Code, Claude Desktop, Cursor, or OpenCode.</strong><br>
  Run the full 18-tool workflow offline with zero COMSOL license in Mock mode, or connect to a licensed workstation for live solves.
</p>

[![PyPI](https://img.shields.io/pypi/v/comsol-mcp.svg?style=flat-square)](https://pypi.org/project/comsol-mcp/)
[![Glama MCP Server](https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp/badges/score.svg)](https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp)
[![CI on main](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml)
[![COMSOL 6.4 benchmark](https://img.shields.io/badge/COMSOL-6.4%20verified-167a68?style=flat-square)](#comsol-64-benchmark)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-316192?style=flat-square)](pyproject.toml)
[![MIT License](https://img.shields.io/badge/license-MIT-62449c?style=flat-square)](LICENSE)

<p>
  <a href="#quick-start">Quick start</a> ·
  <a href="#live-verification-results">Live verification</a> ·
  <a href="#18-mcp-tools-overview">Tools &amp; resources</a> ·
  <a href="#comsol-version-compatibility--community">Compatibility &amp; roadmap</a> ·
  <a href="https://github.com/lesong521-cell/COMSOL-MCP/releases">Releases</a> ·
  <a href="README_ZH.md">中文文档</a>
</p>

<p>
  <strong>Listed on</strong>
  <a href="https://registry.modelcontextprotocol.io/v0.1/servers/io.github.lesong521-cell%2Fcomsol-mcp/versions/latest">Official MCP Registry</a> ·
  <a href="https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp">Glama</a> ·
  <a href="https://getmcpindex.com/s/io-github-lesong521-cell-comsol-mcp">getmcpindex</a> ·
  <a href="https://mcp.liqiwa.com/s/lesong521-cell--COMSOL-MCP.html">MCP Radar</a>
  <br>
  <sub><a href="https://mcpcost.ulehla.dev/s/io.github.lesong521-cell/comsol-mcp">Independent stdio probe (mcpcost)</a> verified 18 tools in PyPI v0.4.0.</sub>
</p>

</div>

---

<div align="center">

![Joule heating at three voltages. The schematic shows the 2 V bar and the chart compares live COMSOL nodes with analytical profiles](docs/images/joule-heating.svg)

<p>
  When bias doubles from <strong>1 V to 2 V</strong>, the peak temperature rise in this constant-conductivity bar quadruples from <strong>12.5 K to 50.0 K</strong>.<br>
  <sub>Markers sample exported COMSOL 6.4.0.293 nodes; curves show analytical profiles (wireframe is illustrative).</sub><br>
  <a href="docs/verification/multiphysics.md">Heating &amp; flow results</a> ·
  <a href="examples/08_joule_heating.py">Python / MCP benchmark</a> ·
  <a href="examples/java/README.md">Standalone Java benchmark</a>
</p>

</div>

<details>
<summary>Watch the zero-license Mock demo (runs without COMSOL installed)</summary>

<div align="center">

![Animated Mock demo showing MCP connection, boundary selection, preflight, and temperature field export for 3D heat conduction](docs/images/mock-mcp-demo.gif)

*An independent Python client drives the 18-tool MCP server over `stdio`. Mock mode produces synthetic fields and requires no COMSOL installation.*

</div>

</details>

## Why `comsol-mcp`?

<table>
<tr>
<td width="50%" valign="top">

### Zero-License Tryout &amp; `.mph` Inspector
- Try the full 18-tool workflow immediately via `uvx` or GHCR Docker with zero COMSOL license.
- Inspect any saved `.mph` archive offline (`comsol-mcp inspect model.mph`) for version, parameters, physics tags, and SHA-256 without launching a JVM.

</td>
<td width="50%" valign="top">

### Verification-First Guardrails
- **Spatial Boundary Catalog** maps faces to `x_min`–`z_max` bounds &amp; centroids — fixing split-face silicon die error from `0.01476 K` to **`0.000005 K`** across 24,673 nodes.
- Explicit `dataset_tag` + `solution_index` prevents stale-study reads; `client-server` default avoids COMSOL 6.4 embedded JVM `HeatTransfer` crashes.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### Reproducible Python &amp; Java Export
- Export JPype-safe standalone `mph` Python scripts (`export_script`) and native COMSOL `.java` source (`export_java`).
- Automatic `.bak-*` backups on overwrites, SHA-256 export digests, and deterministic `model_fingerprint` tracking.

</td>
<td width="50%" valign="top">

### Live Desktop GUI &amp; Remote Server
- Attach to an active `comsol mphserver` (`--comsol-port 2036`) to watch AI model edits appear live inside COMSOL Desktop.
- Serve remote workstations safely over `streamable-http` with constant-time Bearer token auth and `--workspace-dir` path sandboxing.

</td>
</tr>
</table>

### Architecture &amp; Workflow

```mermaid
flowchart LR
    subgraph Clients["MCP Clients"]
        C1["Codex CLI"]
        C2["Claude Code &amp; Desktop"]
        C3["Cursor &amp; OpenCode"]
    end

    subgraph Server["comsol-mcp Server (stdio / streamable-http)"]
        T["18 Tools &amp; 8 Resources"]
        G["COMSOL 6.1-6.4 Guardrails"]
        S["Spatial Boundary Catalog"]
        P["Preflight &amp; Study Selectors"]
        T --> G --> S --> P
    end

    subgraph Backends["Execution Backends"]
        M["Mock Backend (0-License Offline)"]
        L["Live COMSOL 6.1-6.4 (client-server / Desktop GUI)"]
    end

    subgraph Outputs["Reproducible Artifacts"]
        O1["mph Python &amp; Native .java"]
        O2["Nodal CSV &amp; PNG Slices"]
        O3["SHA-256 &amp; .bak Backups"]
    end

    Clients --> Server
    P --> M
    P --> L
    M --> Outputs
    L --> Outputs
```

## Live verification results

All live numerical checks below were executed on **Windows with COMSOL 6.4.0.293** in `client-server` mode, alongside **147 offline unit and Mock integration tests** (`pytest`).

| Benchmark / Suite | Scope | Key Live Result (COMSOL 6.4.0.293) | Evidence &amp; Data |
| :--- | :--- | :--- | :--- |
| **4-Physics Analytical Matrix** | 16 cases (Conduction, Electrostatics, Bending, Thermal Expansion) | **15 / 16** within tolerance; aluminum bar axial tip **115.069 µm** vs **115.000 µm** 1D ref; byte-identical CSVs across 2 `stdio` + 1 HTTP runs | [Methods](docs/verification/comsol-64-windows.md) · [CSV](docs/verification/cases.csv) |
| **Joule Heating (3 Voltages)** | `0 V`, `1 V`, `2 V` (`ElectricCurrents` + `HeatTransfer`) | Peak rise quadruples **12.5 K → 50.0 K**; max residual **0.0000917 K** &amp; **0.24 µV** at 2 V across 15,191 nodes (`usestol=on`, `stol=1e-6`) | [Report](docs/verification/multiphysics.md) · [CSV](docs/verification/joule.csv) |
| **Independent Java Batch** | `JouleHeating.java` via `comsolcompile` + `comsolbatch` | **49.966 K** center rise (`0.067%` err), **15.998 W** volume integral; disabled-coupling negative control drops to `-0.000438 K` and fails as expected | [Java guide](examples/java/README.md) |
| **Split-Face Silicon Die** | `60 × 60 × 5 µm` die with cylindrical partition | Restoring circular patch selections cut max error across all **24,673 nodes** from `0.01476 K` to **`0.000005 K`** (`0` points &gt; `0.001 K`) | [Field results](docs/verification/field-results.md#split-chip-faces) |
| **Multi-Study Dataset Selection** | Stationary (`dset1`) + Frequency sweep (`dset2`: 10 &amp; 20 Hz) | Distinguishes static (`5.063538 µm`), 10 Hz (`5.063729 µm`), 20 Hz (`5.064302 µm`); CSV peak match `&lt; 1e-7`; static state recovered on reopen | [Study selection](docs/verification/field-results.md) |
| **Nonisothermal Flow** | `LaminarFlow` + `HeatTransferInFluids` (`0` vs `1 µm/s` inlet) | Nearest-node probe drops from `305.034 K` (zero flow) to `304.429 K` at `1 µm/s` (peak speed `1.658 µm/s`) | [Flow notes](docs/verification/multiphysics.md#nonisothermal-flow-and-acoustics) |
| **Automated Regression Suite** | CI + local COMSOL workstation | **147** offline unit/Mock E2E tests + **10** licensed COMSOL 6.4 live tests pass | [Unit &amp; live tests](#tests) |

> [!NOTE]
> **Scope &amp; transparency:** In the 16-case matrix, the intentionally coarse 36-element cantilever mesh exceeded its 3% tolerance (`3.44%`), while refining to 421 elements reduced error to `0.67%`. Live numerical solves are currently verified only on **COMSOL 6.4.0.293 (Windows)**; COMSOL `6.1`–`6.3` have offline selector, mismatch, and Mock coverage only. `AcousticStructureBoundary` was verified for node creation and bindings on a single-domain probe (no multi-domain acoustic–structure solve claimed).

## Quick start

### 1. Install and check the CLI

**v0.5.0** includes explicit COMSOL `6.1`–`6.4` selection, multi-study `dataset_tag` + `solution_index` selectors, the `FrequencyDomain` step fix, and native `export_java`. Try Mock mode in seconds with `uvx` or install from [PyPI](https://pypi.org/project/comsol-mcp/):

```bash
# Zero-install offline Mock server via uvx
uvx comsol-mcp serve --backend mock

# Or install / upgrade via pip (offline Mock mode)
python -m pip install -U comsol-mcp
comsol-mcp doctor --backend mock

# On a licensed COMSOL workstation (installs mph + jpype1)
python -m pip install -U "comsol-mcp[comsol]"
comsol-mcp doctor --check-live

# Inspect any saved .mph archive offline (no COMSOL license required)
comsol-mcp inspect path/to/model.mph

# Or run the zero-Python Docker Mock image via GitHub Packages
docker run -i --rm ghcr.io/lesong521-cell/comsol-mcp:latest
```

<details>
<summary>Alternative: install from GitHub Releases wheel or from source</summary>

Download the `.whl` from the [latest GitHub Release](https://github.com/lesong521-cell/COMSOL-MCP/releases/latest), or install directly from the v0.5.0 wheel / source:

```bash
# GitHub Releases wheel (or point to your downloaded .whl file)
python -m pip install https://github.com/lesong521-cell/COMSOL-MCP/releases/download/v0.5.0/comsol_mcp-0.5.0-py3-none-any.whl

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

Once connected (either `comsol-mock` or live `comsol`), paste any of these prompts into your client:

- **Build &amp; verify thermal expansion from scratch**:
  > Build a 100 × 20 × 20 mm aluminum bar in COMSOL, fix `x_min` at 300 K and heat `x_max` to 400 K, couple ThermalExpansion, run preflight and solve, then export temperature/displacement PNG slices and a standalone `mph` Python script.
- **Coupled Joule heating &amp; native Java export**:
  > Build a 100 × 20 × 20 mm conductor (`σ = 1000 S/m`, `k = 10 W/(m·K)`), hold both ends at 300 K with 0 V on `x_min` and 2 V on `x_max`, couple JouleHeating, solve, report peak temperature rise, and export native Java source via `export_java`.
- **Inspect multi-study `.mph` &amp; sweep a parameter**:
  > Open my existing COMSOL model, inspect `data.tree.solution_datasets` to verify which dataset belongs to which study, sweep `T_hot` over `350, 400, 450, 500 K`, and report min/max/mean temperature for each point.

> [!TIP]
> Always call `model_preflight_check` explicitly before `study_solve`. In multi-study models, run `model_manage(action="inspect")` to confirm `dataset_tag` and pass the same `dataset_tag` and 1-based `solution_index` to both `field_evaluate` and `result_export`. See [worked example &amp; limits](docs/verification/field-results.md).

### 4. Live COMSOL Desktop GUI Sharing (`--comsol-port`)

Want to watch AI edits appear live inside COMSOL Desktop while running MCP tools? Start a COMSOL Server, attach COMSOL Desktop to it (`File -> Client Server -> Connect to Server`), and point `comsol-mcp` to the same port:

```bash
comsol mphserver -port 2036
comsol-mcp serve --comsol-port 2036 --cores 4
```

### 5. Remote Workstation Mode (`streamable-http` with Auth &amp; Workspace Jail)

On the machine with COMSOL installed:

```bash
export COMSOL_MCP_AUTH_TOKEN="replace-with-strong-secret"
comsol-mcp serve --transport streamable-http --host 127.0.0.1 --port 8000 --cores 8 \
  --workspace-dir /path/to/simulations
```

Connect remotely through an HTTPS reverse proxy or an SSH tunnel. Non-loopback binds require a Bearer token by default. Each process serves a single trust domain, with models and jobs shared among authorized clients. [Security policy](SECURITY.md)

## COMSOL 6.4 benchmark

<div align="center">

![COMSOL 6.4 simulation of an aluminum bar showing 300 to 400 K temperature and up to 118.139 micrometers of displacement](docs/images/comsol-thermal-expansion.png)

*COMSOL 6.4.0.293 results for a 100 × 20 × 20 mm aluminum bar. Temperature and displacement magnitude on the undeformed geometry; 15,191 exported nodes per field.*

</div>

A stationary heat-transfer and solid-mechanics solve couples a **300 K fixed end** at `x = 0` to a **400 K free end** at `x = 100 mm`. The spatial boundary catalog resolves both faces automatically.

| Quantity | Live result |
| --- | ---: |
| Calculated temperature range | `300.000–399.993 K` |
| Mean axial tip displacement (`u`) | `115.069 µm` (1D ref: `115.000 µm`) |
| Maximum displacement magnitude (`solid.disp`) | `118.139 µm` |

[Original temperature slice](docs/images/coupled_temperature.png) · [Original displacement slice](docs/images/coupled_displacement.png) · [Benchmark source](examples/04_coupled_thermal_expansion_3d.py)

```bash
python examples/04_coupled_thermal_expansion_3d.py --live --output-dir outputs/bench04
```

### Runnable examples

| Example | Physics / Workflow | Live / Mock Support | Source |
| :--- | :--- | :--- | :--- |
| **00** | Animated stdio heat-conduction walkthrough | Mock | [00_mock_mcp_demo.py](examples/00_mock_mcp_demo.py) |
| **01** | 3D steady heat conduction | Mock &amp; Live 6.4 | [01_heat_conduction_3d.py](examples/01_heat_conduction_3d.py) |
| **02** | Cantilever beam bending (mesh convergence) | Mock &amp; Live 6.4 | [02_cantilever_beam_3d.py](examples/02_cantilever_beam_3d.py) |
| **03** | Parallel-plate electrostatics | Mock &amp; Live 6.4 | [03_parallel_plate_capacitor_3d.py](examples/03_parallel_plate_capacitor_3d.py) |
| **04** | Coupled thermal expansion (aluminum bar) | Mock &amp; Live 6.4 | [04_coupled_thermal_expansion_3d.py](examples/04_coupled_thermal_expansion_3d.py) |
| **05** | 16-case live verification matrix | Live 6.4 | [05_live_verification_matrix.py](examples/05_live_verification_matrix.py) |
| **06** | Existing model parametric sweep (CSV + plot) | Mock &amp; Live 6.4 | [06_parametric_sweep.py](examples/06_parametric_sweep.py) |
| **07** | Split-face silicon die thermal control | Mock &amp; Live 6.4 | [07_chip_tsv_thermal.py](examples/07_chip_tsv_thermal.py) · [Nodal data](docs/verification/field-results.md#split-chip-faces) |
| **08** | 3-voltage Joule heating (`0 / 1 / 2 V`) + SVG report | Mock &amp; Live 6.4 | [08_joule_heating.py](examples/08_joule_heating.py) |
| **Java** | Standalone COMSOL Java batch cross-check | Live 6.4 | [examples/java/README.md](examples/java/README.md) |

## 18 MCP Tools Overview

| Category | Tools |
| :--- | :--- |
| **Diagnostics &amp; Model** | `comsol_doctor`, `model_create`, `model_manage` (`open`/`save`/`close`/`list`/`inspect`/`inspect_file`/`export_script`/`export_java`) |
| **Parameters &amp; Geometry** | `param_set`, `geom_add_primitive`, `geom_operation`, `geom_build` |
| **Physics &amp; Materials** | `selection_create`, `material_define` (12 built-in presets), `physics_add`, `boundary_add`, `multiphysics_add` |
| **Mesh &amp; Solve** | `mesh_build`, `model_preflight_check`, `study_solve` (sync/async), `job_status` |
| **Post-Processing** | `field_evaluate` (nodal stats &amp; nearest-node probes), `result_export` (PNG slice or CSV) — both accept `dataset_tag` &amp; 1-based `solution_index` |

### MCP Resources &amp; Prompts

| Kind | URI / Name | Purpose |
| :--- | :--- | :--- |
| Resource | `comsol://api/capabilities` | Release selectors, coupling bindings, and benchmark coverage |
| Resource | `comsol://api/verified-tags/6.4` | Legacy API tag registry with version notes |
| Resource | `comsol://guides/live-gui-session` | Guide for sharing a live COMSOL Desktop GUI session (`--comsol-port`) |
| Resource | `comsol://knowledge/physics-guides` | Recipes for Heat Transfer, Solid Mechanics, Thermal Expansion, Electrostatics, Laminar Flow, Acoustics, PDEs |
| Resource | `comsol://knowledge/troubleshooting` | Top COMSOL 6.4 / MPh / JPype failure modes and exact fixes |
| Resource | `comsol://knowledge/best-practices` | Verification-first simulation checklist |
| Resource | `comsol://model/{model_id}/tree` | Live structured model tree JSON |
| Resource | `comsol://model/{model_id}/script` | Live standalone Python (`mph`) script |
| Prompt | `guided_simulation_workflow` / `troubleshoot_comsol_issue` | Guided modeling and diagnostic prompt templates |

## COMSOL Version Compatibility &amp; Community

`doctor`, `serve`, and the verification scripts accept `--comsol-version` (`6.1`, `6.2`, `6.3`, `6.4`, or `auto`, overriding `COMSOL_MCP_COMSOL_VERSION`). Start a new process to switch versions; a missing or mismatched release fails fast.

| Version or workflow | Evidence |
| --- | --- |
| `6.1`, `6.2`, `6.3` | Offline startup, mismatch guard, and Mock workflow checks. Live solves pending community reports |
| `6.4.0.293` (Windows) | Live conduction, electrostatics, mechanics, thermal expansion, Joule heating, split-face chip, and nonisothermal flow |
| Acoustic–structure coupling | Node and binding checks only. The single-domain test had an empty selection |

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
comsol-mcp serve --comsol-version 6.4 --session client-server
```

Substitute your installed release or use `auto` for MPh discovery. Check licensed modules and save older models to new paths. Use `model_manage(action="export_java", model_id=..., path="Bar2V.java")` for native Java source from a live model (review local paths and history before sharing).

<a name="supported-multiphysics-gallery"></a>

<details>
<summary>Illustrative multiphysics gallery (Python / SciPy visual previews of supported domains)</summary>

![Illustrative 2x2 multiphysics gallery showing thermal TSV conduction, micro-electrode electrostatics, microchannel laminar flow, and acoustic resonator fields](docs/images/multiphysics-showcase.png)

![Illustrative 3D thermal surface and finite-element structural vibration mode shapes](docs/images/multiphysics-3d-modes.png)

*Illustrative field visualizations (generated via Python/SciPy PDE solvers) highlighting the multiphysics domains covered by `comsol-mcp` (`HeatTransfer`, `Electrostatics`, `LaminarFlow`, `PressureAcoustics`, and `SolidMechanics`). For live COMSOL 6.4.0.293 solver exports, see [Live verification results](#live-verification-results).*

</details>

[Reproduction and limits](docs/verification/multiphysics.md) · [Related projects (Chinese)](docs/research/comsol-projects.zh.md) · [v0.3.0 Release &amp; Benchmark Summary](https://github.com/lesong521-cell/COMSOL-MCP/discussions/1) · [COMSOL 6.0–6.4 Compatibility Check-In](https://github.com/lesong521-cell/COMSOL-MCP/discussions/2)

## Tests

```bash
# Offline unit + full 18-tool Mock E2E tests (runs in GitHub Actions CI)
pytest tests/unit tests/integration_mock -v

# Live COMSOL 6.4 E2E tests (Heat Transfer, Solid Mechanics, Electrostatics, Thermal Expansion, Flow, Study Selection)
pytest -m live_comsol tests/integration_live -v

# End-to-end numerical verification matrix (saves analytical comparisons, MCP records, nodal CSVs, and .mph files)
python examples/05_live_verification_matrix.py --output-dir outputs/live-verification
```

The matrix includes a deliberately coarse beam mesh and reports each case against its tolerance. It exits with a nonzero status if any case misses its tolerance. Use `--case` to repeat a selected case in a fresh session.

---

## Citation &amp; License

<img src="docs/images/canva-joule.png" align="right" width="180" alt="Conceptual electrothermal illustration generated in Canva">

If `comsol-mcp` helps your research, use GitHub's **Cite this repository** button (backed by [CITATION.cff](CITATION.cff)).

MIT License — see [LICENSE](LICENSE).
