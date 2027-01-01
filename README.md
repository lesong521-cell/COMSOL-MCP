<p align="center">
  <picture>
    <source media="(max-width: 700px) and (prefers-color-scheme: dark)" srcset="docs/images/hero-dark-compact.webp">
    <source media="(max-width: 700px)" srcset="docs/images/hero-light-compact.webp">
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.webp">
    <img src="docs/images/hero-light.webp" width="100%" alt="comsol-mcp · Multiphysics for AI agents. The meshed impeller is an AI illustration.">
  </picture>
</p>

<p align="center">
  <strong>Build, solve and inspect COMSOL Multiphysics® models with your AI assistant.</strong><br>
  Try 34 tools in Mock mode without a license. Connect a licensed workstation to solve models and export fields.
</p>

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-lesong521-cell-comsol-mcp-338ff65d/badge.svg)](https://www.tensorblock.co/mcp/servers/github-lesong521-cell-comsol-mcp-338ff65d)

<p align="center">
  <a href="https://pypi.org/project/comsol-mcp/"><img src="https://img.shields.io/pypi/v/comsol-mcp?style=flat-square&amp;color=2463c5" alt="PyPI"></a>
  <a href="https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml"><img src="https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-087e76?style=flat-square" alt="MIT"></a>
</p>

<p align="center">
  <a href="#quick-start"><strong>Start</strong></a> ·
  <a href="#industrial-gallery">Gallery</a> ·
  <a href="#how-it-works">Workflow</a> ·
  <a href="#examples">Examples</a> ·
  <a href="#live-verification-results">Results</a> ·
  <a href="#ecosystem--discovery">Assessments</a> ·
  <a href="README_ZH.md">中文</a>
</p>

## Quick start

### Try Mock without Codex, COMSOL or a repository clone

The script starts its own local MCP server and uses **synthetic data** to demonstrate heat conduction in a 100 mm cube. No COMSOL solver runs.

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/). Open [00_mock_mcp_demo.py at v1.0.0](https://github.com/lesong521-cell/COMSOL-MCP/blob/v1.0.0/examples/00_mock_mcp_demo.py) and click **Download raw file**. Save the script in an empty folder.
2. Open a terminal in that folder and run the command below. On the first run, uv may download Python 3.12 and the dependencies.

```bash
uv run --no-project --isolated --python 3.12 --with comsol-mcp==1.0.0 ./00_mock_mcp_demo.py --output-dir ./mock-run
```

Look for `backend=mock` and `midpoint: 350.0 K` in the terminal. Open `mock-run/` to check the three exports.

- `temperature_slice.png` shows a temperature slice.
- `temperature_nodes.csv` lists node coordinates and temperatures.
- `reproduce_heat3d.py` is a script for a licensed COMSOL installation with the `[comsol]` extra. You can inspect it without running it.

The folder also contains `server.log` for troubleshooting. [Share feedback](https://github.com/lesong521-cell/COMSOL-MCP/discussions/2) with your OS and which files appeared or where you got stuck. No model files needed.

### Connect an AI client

With [uv](https://docs.astral.sh/uv/) installed, choose the command for your client. Mock uses synthetic data for tool calls and exports.

**Codex CLI**

```bash
codex mcp add comsol-mock -- uvx comsol-mcp serve --backend mock
```

**Claude Code**

```bash
claude mcp add comsol-mock -- uvx comsol-mcp serve --backend mock
```

Try this prompt or explore the [runnable examples](#examples).

> Use comsol-mock to build a 100 × 20 × 20 mm heat conduction model. Hold opposite ends at 300 K and 400 K. Mesh the bar, run preflight and solve. Export a temperature slice as PNG, the nodes as CSV and a Python script to reproduce the model.

<details>
<summary>Watch the offline demo</summary>

**Offline demo (Mock)** · Select a boundary, run preflight and export a temperature slice using synthetic data.

![Offline Mock demo of an MCP connection, boundary selection, preflight and temperature export with synthetic data](docs/images/mock-mcp-demo.gif)

</details>

<details>
<summary><strong>Other clients</strong> · Claude Desktop, Cursor, Cline, Cherry Studio and OpenCode</summary>

Merge the `comsol-mock` entry into your configuration. The separate `comsol` entry requires the live dependencies.

- [Claude Desktop](integrations/claude-desktop/claude_desktop_config.json) uses `claude_desktop_config.json`.
- [Cursor](integrations/cursor/mcp.json) reads `.cursor/mcp.json` or `~/.cursor/mcp.json`. Use the same command and arguments in Cline or Cherry Studio.
- [OpenCode](integrations/opencode/opencode.json) uses `opencode.json` at your project root.
- For a local CLI install, see the [Codex configuration](integrations/codex/config.toml.example), [modeling skill](integrations/codex/SKILL.md) and [Claude Code setup](integrations/claude-code/README.md).

</details>

<details>
<summary><strong>Run locally</strong> · pip, Docker, offline inspection and demo setup</summary>

Local installs require [Python 3.10+](pyproject.toml). Choose an option below. Skip manual server startup when your client launches it for you.

```bash
# Start a Mock server over stdio
uvx comsol-mcp serve --backend mock

# Install the CLI and inspect an archive without starting a JVM
python -m pip install -U comsol-mcp
comsol-mcp doctor --backend mock
comsol-mcp inspect path/to/model.mph

# Docker
docker run -i --rm ghcr.io/lesong521-cell/comsol-mcp:latest
```

[Download a release wheel](https://github.com/lesong521-cell/COMSOL-MCP/releases/latest) or run the [heat conduction demo](examples/00_mock_mcp_demo.py) from source.

```bash
git clone https://github.com/lesong521-cell/COMSOL-MCP.git comsol-mcp
cd comsol-mcp
python -m pip install -e ".[dev]"
python examples/00_mock_mcp_demo.py
```

The demo writes a PNG slice, nodal CSV and `mph` script to `outputs/mock-demo/`.

</details>

<details>
<summary><strong>Connect COMSOL</strong> · Licensed workstation, shared Desktop session and remote access</summary>

Install the live dependencies on a licensed workstation, check the connection, then choose the registration command for your client.

```bash
python -m pip install -U "comsol-mcp[comsol]"
comsol-mcp doctor --check-live
```

**Codex CLI**

```bash
codex mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

**Claude Code**

```bash
claude mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

The default `client-server` mode avoids a known Heat Transfer initialization issue in the embedded COMSOL 6.4 JVM. See the [technical notes](SPEC.md).

**Share a Desktop session.** Run `comsol mphserver -port 2036`. In COMSOL Desktop, choose **File → Client Server → Connect to Server**, connect to that port and attach the MCP server to the same session.

```bash
comsol-mcp serve --comsol-port 2036 --cores 4
```

**Connect remotely.** Set a private Bearer token and a workspace directory on the workstation. Use an HTTPS reverse proxy or SSH tunnel. Authorized clients on one server process share models and jobs. See the [security policy](SECURITY.md).

```bash
export COMSOL_MCP_AUTH_TOKEN="replace-with-strong-secret"
comsol-mcp serve --transport streamable-http --host 127.0.0.1 --port 8000 --cores 8 \
  --workspace-dir /path/to/simulations
```

</details>

<details>
<summary>Remote clusters and Slurm</summary>

[Cluster setup](docs/verification/remote-hpc-slurm.md) · [Solve and reload evidence](docs/verification/remote-hpc-summary.json)

For key-based SSH, run `comsol-mcp hpc init --ssh-target user@login --remote-workdir /scratch/user/comsol --scheduler slurm --output hpc.toml --check`. Resume from a checkpoint after edits and group fields and integrals into one job. For 2FA or Windows OpenSSH, see the persistent session option. COMSOL 6.4 solves, reloads and headless connections were tested on Windows. Linux Slurm scheduling used simulated commands.

</details>

## Industrial gallery

COMSOL 6.4 solved these tutorials over MCP. Select a native plot to inspect the field and legend.

<p align="center">
  <a href="docs/images/industrial-motor.png"><img src="docs/images/industrial-motor.png" width="32%" alt="Magnetic flux density in a permanent magnet motor"></a>
  <a href="docs/images/industrial-vane.png"><img src="docs/images/industrial-vane.png" width="32%" alt="Total displacement on a cooled turbine stator blade"></a>
  <a href="docs/images/industrial-brake.png"><img src="docs/images/industrial-brake.png" width="32%" alt="Brake disc surface temperature with the pad hidden"></a>
</p>

| Live study | Plotted condition | Peak |
| --- | --- | ---: |
| PM motor · flux density | 200° initial electrical angle | 1.930 T |
| Turbine stator · displacement | 1150 K gas, 650 K coolant | 2.694 mm |
| Disc brake · disc surface temperature | 3.40 s, pad hidden | 407.74 K |

[Reproduction and brake line discrepancy](docs/verification/industrial.md) · [Example 18](examples/18_industrial_gallery.py) · [Field statistics](docs/verification/industrial.csv)

### Two-hot-arm actuator

The two thin arms expand more than the cold arm as they heat up, bending the actuator.

[![Two-hot-arm actuator at 5 V. Top row shows potential and temperature. Bottom row shows total displacement and von Mises stress.](docs/images/actuator-5v.png)](docs/images/actuator-5v.png)

**At 5 V** the peak temperature was 543.92 K, peak displacement was 1.464 µm and peak von Mises stress was 100.96 MPa.

[Reproduce example 15](docs/verification/actuator.md) · [Three voltage steps](docs/verification/actuator.csv) · [COMSOL model 8493](https://www.comsol.com/model/thermal-actuator-parameterized-8493)

<a name="why-comsol-mcp"></a>
<a name="architecture--workflow"></a>

## How it works

<picture>
  <source media="(max-width: 640px)" srcset="docs/images/workflow-compact.svg">
  <img src="docs/images/workflow.svg" width="100%" alt="The client sends modeling and preflight requests to comsol-mcp. Choose synthetic data with Mock or a live COMSOL solve, then export PNG and CSV files.">
</picture>

1. **Identify the boundaries.** Select faces by position. For partitioned geometry, check the total area of the patches before solving.
2. **Choose the solution.** Match the dataset to its study. Use the same solution for evaluation and export.
3. **Keep the model reproducible.** Export a standalone Python script or generate native Java source on a licensed workstation.

<details>
<summary>Tool calls, parameter sweeps and file tracking</summary>

Call `model_preflight_check` before `study_solve`. Pass the same `dataset_tag` and one-based `solution_index` to evaluation and export. Use `export_script` for an `mph` Python script and `export_java` for Java source on a live model.

Use `model_manage(action="inspect")` to check `data.tree.solution_datasets` before reading a reopened model with multiple solutions. For complex fields, choose `abs()`, `real()` or `imag()`. See the [worked example](docs/verification/field-results.md).

> Open my .mph model and check its studies and datasets. Sweep T_hot over 350, 400, 450 and 500 K. Run preflight before each solve and report the minimum, maximum and mean temperature at each step.

Keep `.bak-*` backups when overwriting a model. Use SHA-256 digests and `model_fingerprint` to track exports and model state. Save older models as copies and review local paths and history before sharing Java files.

</details>

<a name="runnable-examples"></a>

## Examples

| Source | Backend |
| --- | --- |
| [00 · Heat conduction over stdio](examples/00_mock_mcp_demo.py) | Mock |
| [01 · 3D steady heat conduction](examples/01_heat_conduction_3d.py) | Mock / Live 6.4 |
| [02 · Cantilever bending](examples/02_cantilever_beam_3d.py) | Mock / Live 6.4 |
| [03 · Parallel-plate electrostatics](examples/03_parallel_plate_capacitor_3d.py) | Mock / Live 6.4 |
| [04 · Thermal expansion](examples/04_coupled_thermal_expansion_3d.py) | Mock / Live 6.4 |
| [05 · 16-case verification matrix](examples/05_live_verification_matrix.py) | Live 6.4 |
| [06 · Parameter sweep on a saved model](examples/06_parametric_sweep.py) | Mock / Live 6.4 |
| [07 · Split-face silicon die](examples/07_chip_tsv_thermal.py) | Mock / [Live 6.4](#chip-inspect) |
| [08 · Joule heating at three voltages](examples/08_joule_heating.py) | Mock / Live 6.4 |
| [09 · Closed-end duct frequency sweep](examples/09_acoustic_duct.py) | Mock / Live 6.4 |
| [10 · Isothermal SOFC polarization](examples/10_sofc_polarization.py) | Mock / Live 6.4 |
| [11 · Wave optics reflection and transmission sweep](examples/11_wave_optics.py) | Mock / Live 6.4 |
| [12 · Two-way fluid–structure interaction](examples/12_fsi.py) | Live 6.4 with installed tutorial |
| [13 · Water electrolyzer polarization sweep (PEM1D / Alkaline2D / SCD+Thermal)](examples/13_electrolyzer_polarization.py) | Mock / Live 6.4 |
| [14 · Water electrolyzer multiphysics showcase](examples/14_electrolyzer_showcase_3d.py) | Mock / Live 6.4 |
| [15 · Electrothermal actuation and structural response](examples/15_thermal_actuator.py) | [Live 6.4 with installed tutorial](docs/verification/actuator.md) |
| [16 · Batch and headless connections](examples/16_remote_hpc_batch_verify.py) | [Windows live and simulated scheduling](docs/verification/remote-hpc-slurm.md) |
| [17 · Air cathode](examples/17_air_battery_cathode.py) | [Live and negative control](docs/verification/air-cathode.md) |
| [18 · PM motor, turbine stator and disc brake](examples/18_industrial_gallery.py) | [Live 6.4 with installed tutorials](docs/verification/industrial.md) |
| [19 · PV module mechanical load (IEC 61215 wind/snow + modal)](examples/19_pv_module_load.py) | [Mock / Live 6.4](docs/verification/pv-module-load.md) |
| [20 · Electrostatic force, Moving Mesh & MEMS pull-in](examples/20_electrostatic_force.py) | [Mock / Live 6.4](docs/verification/electrostatic-force.md) |
| [21 · Electromagnetics (parallel wires, induction heating, RF cavity, Helmholtz coil)](examples/21_electromagnetics.py) | [Mock / Live 6.4](docs/verification/electromagnetics.md) |
| [22 · Lithium crystallization, plating, dendrite growth & Sand's time](examples/22_lithium_plating.py) | [Mock / Live 6.4](docs/verification/lithium-plating.md) |
| [23 · Ultrasonic NDT (pulse-echo, PZT-5H, 45° angle-beam, immersion, Lamb dispersion)](examples/23_ultrasonic_ndt.py) | [Mock / Live 6.4](docs/verification/ultrasonic-ndt.md) |
| [Java · Standalone Joule heating cross-check](examples/java/README.md) | Live 6.4 |

## Live verification results

<p align="center">
  <strong>Live checks</strong> · <a href="#16-additional-steady-state-cases">15/16&nbsp;steady-state</a> · <a href="#live-verification-results">3/3&nbsp;Joule</a> · <a href="#duct-and-sofc">3/3&nbsp;acoustics · 8/8&nbsp;SOFC</a> · <a href="#electrolyzer">3D water electrolysis</a> · <a href="#wave-optics">9/9&nbsp;optics</a>
</p>

### Electromagnetics (native COMSOL 6.4 renders)

Live COMSOL 6.4.0.293 solves across **2D parallel wires** (`0.283%` Ampere force error, `0.042%` Newton's 3rd law), **2D axisymmetric induction heating** (`10 kHz, 800 A`, `Q_em = Q_conv = 17.043924 W`, `6.06e-12` energy balance, plus `0 W` omitted-`AmperesLawSolid` control), **3D WR-90 RF cavity** (`9.2727 GHz`, `0.0058%` error; `Q = 7769.73`, `0.0030%` error), and official `helmholtz_coil.mph` — all exported directly through COMSOL's native `PlotGroup` + `Image` engine (`format="native_png"`).

<p align="center">
  <a href="docs/images/em-parallel-wires-2d-native.png"><img src="docs/images/em-parallel-wires-2d-native.png" width="32%" alt="COMSOL 6.4 native 2D parallel wires |B| and Az contours"></a>
  <a href="docs/images/em-induction-bfield-3d-native.png"><img src="docs/images/em-induction-bfield-3d-native.png" width="32%" alt="COMSOL 6.4 native 3D cutaway induction heating billet and coil |B|"></a>
  <a href="docs/images/em-cavity-resonator-3d-native.png"><img src="docs/images/em-cavity-resonator-3d-native.png" width="32%" alt="COMSOL 6.4 native 3D WR-90 RF cavity TE101 |E|"></a>
</p>

<p align="center">
  <a href="docs/images/em-induction-heating-3d-native.png"><img src="docs/images/em-induction-heating-3d-native.png" width="49%" alt="COMSOL 6.4 native 3D cutaway induction heating temperature T (K)"></a>
  <a href="docs/images/em-helmholtz-coil-3d-native.png"><img src="docs/images/em-helmholtz-coil-3d-native.png" width="49%" alt="COMSOL 6.4 native 3D Helmholtz coil |B| tutorial render"></a>
</p>

[Reproduce example 21 & API guards](docs/verification/electromagnetics.md) · [Parallel wires CSV](docs/verification/em-parallel-wires-2d.csv) · [Induction heating CSV](docs/verification/em-induction-heating-2daxi.csv) · [RF cavity CSV](docs/verification/em-cavity-resonator-3d.csv)

### Lithium plating, dendrite growth & Sand's time (native COMSOL 6.4 renders)

Live COMSOL 6.4.0.293 transient solves with Deformed Geometry compare **DC plating** (`y_tip: 4.000 → 10.299 µm`, protrusion amp `+0.149 µm`, Faraday error `3.74%`), **dual-physics pulse-reverse plating** (protrusion amp **`-0.311 µm`**, `-7.8%` leveling), **static control** (`dy = 0`), **2D binary LiPF₆ Nernst-Planck tertiary current distribution** (`12.74%` Li⁺ depletion, sharp dendrite tip), and **1D Sand's depletion onset** (`621.27` vs `614.19 mol/m³`, `1.15%` max error).

<p align="center">
  <a href="docs/images/li-dendrite-dc-2d-native.png"><img src="docs/images/li-dendrite-dc-2d-native.png" width="49%" alt="COMSOL 6.4 native 2D DC lithium dendrite growth with deformed mesh and streamlines"></a>
  <a href="docs/images/li-dendrite-pulse-2d-native.png"><img src="docs/images/li-dendrite-pulse-2d-native.png" width="49%" alt="COMSOL 6.4 native 2D pulse-reverse suppressed lithium deposition"></a>
</p>

<p align="center">
  <a href="docs/images/li-dendrite-tertiary-conc-native.png"><img src="docs/images/li-dendrite-tertiary-conc-native.png" width="49%" alt="COMSOL 6.4 native 2D binary LiPF6 Li+ concentration polarization and dendrite tip"></a>
  <a href="docs/images/li-plating-1d-onset-native.png"><img src="docs/images/li-plating-1d-onset-native.png" width="49%" alt="COMSOL 6.4 native 1D Li+ concentration depletion curves vs Sand's time"></a>
</p>

[Reproduce example 22 & API guards](docs/verification/lithium-plating.md) · [DC CSV](docs/verification/li-dendrite-dc-2d.csv) · [Pulse-reverse CSV](docs/verification/li-dendrite-pulse-2d.csv) · [Tertiary 2D CSV](docs/verification/li-dendrite-tertiary-2d.csv) · [1D Sand CSV](docs/verification/li-plating-1d-onset.csv)

### Ultrasonic NDT (native COMSOL 6.4 renders)

Live COMSOL 6.4.0.293 solves across **2D pulse-echo** (`500 kHz` steel, `10 mm` zero-thickness `Fracture`, differential A-scan depth `15.71 mm` vs `15.00 mm`, `cp`/`cs` err `8.39e-7`/`7.41e-7`), **coupled PZT-5H piezoelectric wafer** (`VectorBase` + `outofplane="1"` + column-major `StressCharge.eES`, `cp`/`cs` err `5.87e-16`/`1.46e-16`, `7.06 µs` vs `7.03 µs` arrival), **45° angle-beam shear refraction** (`28°` PMMA wedge, `44.80°` pure shear, `2.69×` ray selectivity), **water-aluminum immersion** (`AcousticStructureBoundaryTimeExplicit`, plus `0 m/s` uncoupled control), **Lamb wave `ModeAnalysis`** (100–400 kHz, **A0 `0.0042%`**, **S0 `0.00015%`** max error vs exact Rayleigh-Lamb), and official `piezoacoustic_transducer.mph` (`pg3`).

<p align="center">
  <a href="docs/images/ut-pulse-echo-defect-native.png"><img src="docs/images/ut-pulse-echo-defect-native.png" width="32%" alt="COMSOL 6.4 native 2D pulse-echo scattering off a 10 mm horizontal crack"></a>
  <a href="docs/images/ut-pulse-echo-pzt5h-native.png"><img src="docs/images/ut-pulse-echo-pzt5h-native.png" width="32%" alt="COMSOL 6.4 native 2D coupled PZT-5H piezoelectric ultrasound radiation"></a>
  <a href="docs/images/ut-angle-beam-45deg-native.png"><img src="docs/images/ut-angle-beam-45deg-native.png" width="32%" alt="COMSOL 6.4 native 2D 45 deg angle-beam shear wave hitting a vertical crack"></a>
</p>

<p align="center">
  <a href="docs/images/ut-immersion-water-p-native.png"><img src="docs/images/ut-immersion-water-p-native.png" width="32%" alt="COMSOL 6.4 native 2D immersion testing acoustic pressure in water"></a>
  <a href="docs/images/ut-lamb-mode-native.png"><img src="docs/images/ut-lamb-mode-native.png" width="32%" alt="COMSOL 6.4 native 2D Lamb wave A0 mode profile at 400 kHz"></a>
  <a href="docs/images/ut-official-piezoacoustic-3d-native.png"><img src="docs/images/ut-official-piezoacoustic-3d-native.png" width="32%" alt="COMSOL 6.4 native 3D cutaway acoustic pressure from piezoacoustic_transducer.mph"></a>
</p>

[Reproduce example 23 & API guards](docs/verification/ultrasonic-ndt.md) · [Pulse-Echo CSV](docs/verification/ut-pulse-echo-defect.csv) · [PZT-5H CSV](docs/verification/ut-pulse-echo-pzt5h.csv) · [Angle-Beam CSV](docs/verification/ut-angle-beam-45deg.csv) · [Immersion CSV](docs/verification/ut-immersion-water-al.csv) · [Lamb CSV](docs/verification/ut-lamb-dispersion-2d.csv)

### Electrostatic force & MEMS pull-in

How accurately does an AI agent build coupled `Electrostatics` + `SolidMechanics` + Moving Mesh models without falling into silent COMSOL 6.4 API traps? Across three topologies in COMSOL 6.4.0.293, **3D parallel-plate** `ForceCalculation` and air-side Maxwell stress `es.dnTz` matched theory within **`7.09e-10`** (air) and **`1.37e-9`** (`SiO2`, $\varepsilon_r = 3.9$ via `ChargeConservationSolid`), while verifying the silent `es.unTz = 0.0 N` trap. On the **3D cantilever**, omitting `DeformingDomain` triggered a preflight warning, froze `es.C11` at `18.512 fF`, and underpredicted `6.1 V` deflection by **44.3%** (`-0.406 µm` vs `-0.729 µm`; `FreeTet` beam matches official `es.C11` within `0.48%`, deflection `15.0%` stiffer than official swept hex). On the **2D MEMS resonator**, warm-started `GlobalEquations` + `FullyCoupled` tracked the unstable post-pull-in branch (`-0.05 → -0.45`) in `35 s`, capturing **`Vpi = 63.3738 V @ vrel = -0.370`** (**`0.178%`** error vs official `63.4868 V`).

<p align="center">
  <a href="docs/images/es-cantilever-slices-native.png"><img src="docs/images/es-cantilever-slices-native.png" width="32%" alt="COMSOL 6.4 native 3D electrostatic cantilever multi-slice moving mesh displacement at 6.1 V"></a>
  <a href="docs/images/es-rf-switch-native.png"><img src="docs/images/es-rf-switch-native.png" width="32%" alt="COMSOL 6.4 native 3D RF MEMS switch snap-down displacement"></a>
  <a href="docs/images/es-cap-pressure-native.png"><img src="docs/images/es-cap-pressure-native.png" width="32%" alt="COMSOL 6.4 native 3D capacitive pressure sensor diaphragm displacement"></a>
</p>

<p align="center">
  <a href="docs/images/es-cantilever-3d-native.png"><img src="docs/images/es-cantilever-3d-native.png" width="49%" alt="COMSOL 6.4 native 3D electrostatically actuated cantilever displacement at 6.1 V (10x deformed)"></a>
  <a href="docs/images/es-pull-in-2d-native.png"><img src="docs/images/es-pull-in-2d-native.png" width="49%" alt="COMSOL 6.4 native 2D MEMS resonator pull-in peak displacement at 63.49 V"></a>
</p>

[![comsol-mcp 2D pull-in verification dashboard showing fold-bifurcation Vdc vs vrel curve, electrostatic force, electric energy, and peak von Mises stress](docs/images/es-pull-in-dashboard.png)](docs/images/es-pull-in-dashboard.png)

[Reproduce example 20 & 8 guarded traps](docs/verification/electrostatic-force.md) · [Parallel-plate CSV](docs/verification/es-parallel-plate.csv) · [Cantilever CSV](docs/verification/es-cantilever-3d.csv) · [2D pull-in CSV](docs/verification/es-pull-in-2d.csv)

### PV module mechanical load (IEC 61215)

How does a framed 2 × 1 m solar panel deform under `-2400 Pa` wind uplift and `+5400 Pa` snow load? With swept hexahedral layers and geometric nonlinearity enabled, COMSOL 6.4 matched Navier glass theory within **0.029%**, cut 5-layer `+5400 Pa` deflection by **4.66×** over linear small-strain theory (`8.66 mm` vs `40.36 mm`), and resolved rear-wind silicon tension asymmetry (`108.97 MPa` at `-2400 Pa` vs `54.70 MPa` at `+2400 Pa`) with static force equilibrium $\le 5.20 \times 10^{-7}$.

[![COMSOL 6.4 framed 3D PV module mechanical load dashboard showing mirrored deflection at 5400 Pa, peak first principal stress envelope around four mounting clamps, bidirectional wind-snow sweep response, and safety factors with eigenfrequencies](docs/images/pv-framed-dashboard.png)](docs/images/pv-framed-dashboard.png)

[Reproduce example 19 & dual-glass comparison](docs/verification/pv-module-load.md) · [Framed 4-clamp CSV](docs/verification/pv-framed-clamp.csv) · [Dual-glass CSV](docs/verification/pv-dual-glass.csv)

### 3D water electrolyzer

Where does current concentrate between staggered electrodes? At 2.0 V, the live COMSOL 6.4 solve reached **335.61 K** with **0.00924%** imbalance between electrode currents.

[![3D electrolyte surface current density and coupled temperature](docs/images/comsol-electrolyzer-3d.png)](docs/images/comsol-electrolyzer-3d.png)

[Reproduce](docs/verification/electrolyzer.md#reproduce) · [Download fields](docs/verification/electrolyzer.md#download-the-fields) · [Modeling prompts](#electrolyzer)

### Air cathode

![Oxygen concentration and electrolyte current density at 1.0 V](docs/images/comsol-air-cathode-3d.png)

At 1.0 V the 3D model produced **0.177 A/cm²**. [Reproduce example 17 and its uncoupled control](docs/verification/air-cathode.md) · [3D data](docs/verification/air-cathode-3d.csv)

### Joule heating against an analytical solution

**What happens when you double the voltage?** For this conductor with constant electrical and thermal conductivity, doubling the bias from **1 V to 2 V** quadruples the peak temperature rise from **12.5 K to 50.0 K**. Both ends stay at 300 K and the sides are insulated.

<picture>
  <source media="(max-width: 640px)" srcset="docs/images/joule-profile-compact.svg">
  <img src="docs/images/joule-profile.svg" width="100%" alt="At 0, 1 and 2 V the COMSOL nodes track the analytical curves, with peak temperatures of 300, 312.5 and 350 K.">
</picture>

Lines show the analytical solution and circles sample nodes exported by **COMSOL 6.4.0.293 on Windows**. Each run produced 15,191 temperature samples. The largest temperature residual at 2 V was **0.0000917 K**. The wide view also shows the 2 V surface temperatures. The triangles connect exported nodes for display.

[Python example](examples/08_joule_heating.py) · [Results CSV](docs/verification/joule.csv) · [Methods and tolerances](docs/verification/multiphysics.md) · [Java cross-check](examples/java/README.md)

<details>
<summary>Reproduce the run and check what happens with coupling disabled</summary>

Use a new output directory from the repository root with live dependencies installed.

```bash
python examples/08_joule_heating.py --live --comsol-version 6.4 --export-java --output-dir outputs/joule
```

Electrical conductivity was 1000 S/m and thermal conductivity was 10 W/(m·K). All three voltages met the original limits after tightening the stationary relative tolerance to `1e-6`. At 2 V the largest potential residual was 0.24 µV. A separate Java batch run gave a center rise of 49.966 K and integrated power of 15.998 W. Disabling the coupling reduced the rise to −0.000438 K and failed the check as expected.

To build the model in a connected client, try this prompt.

> Build a 100 × 20 × 20 mm conductor with electrical conductivity 1000 S/m and thermal conductivity 10 W/(m·K). Hold both ends at 300 K. Apply 0 V at x_min and 2 V at x_max. Couple Joule heating, run preflight, solve, report peak temperature rise and export Java source.

</details>

### Two-way fluid–structure interaction in a microchannel

Example 12 checks the flow and solid bindings, four selected edges and `FullyCoupled` mode before a transient solve. Maximum structural displacement was **15.37 µm** at 0.215 s and **8.26 µm** at 4 s. The maximum horizontal motions of the fluid mesh and solid agreed within 5% in both frames. The installed tutorial supplies the ALE mesh and physics setup.

[Run example 12](examples/12_fsi.py) · [Scope and checks](docs/verification/fsi.md) · [Three samples](docs/verification/fsi.csv)

<a name="wave-optics"></a>

### Wave optics and thin-film interference

![Reflectance and transmittance of a 200 nm film with solver samples over the analytical curves](docs/images/wave-optics.svg)

At normal incidence, a lossless 200 nm film with index 1.5 reflects **14.81% at 400 nm and almost nothing at 600 nm**. Example 11 builds the model over MCP, sweeps nine wavelengths and extracts reflected and transmitted power fractions independently from the complex electric field. The largest difference from the analytical solution was **0.082 percentage points**. All nine samples passed the power balance check.

[Run example 11](examples/11_wave_optics.py) · [Reproduction and numerical limits](docs/verification/wave-optics.md) · [Nine-point CSV](docs/verification/wave-optics.csv)

<a name="duct-and-sofc"></a>

### Pressure acoustics and solid oxide fuel cells

![Pressure profiles at three frequencies and the voltage of an 800 °C SOFC at eight operating points](docs/images/acoustics-sofc.svg)

The circles show **COMSOL 6.4** results and the lines show the reference solutions. At 400 Hz the closed end of the duct is out of phase with the inlet. Exporting signed pressure preserves that reversal. The largest error across all three profiles was **0.000178 Pa**.

In the isothermal SOFC example, **0.50 V** gave the highest power density of the eight sampled points, **0.478 W/cm²**. This is a reduced model with fixed gas activities and illustrative parameters. Leaving the electrode reactions at their default temperature caused all seven loaded points to fail.

[Run both examples and check the assumptions](docs/verification/acoustics-sofc.md) · [Duct CSV](docs/verification/acoustic-duct.csv) · [SOFC CSV](docs/verification/sofc.csv) · [Failed temperature check](docs/verification/sofc-default-reaction.csv)

<a name="electrolyzer"></a>

### Water electrolyzer multiphysics (`WaterElectrolyzer` & `ElectrochemicalHeating`)

![COMSOL 6.4 water electrolyzer multiphysics simulation showing 2D staggered rib-channel electrolyte potential, current density magnitude, coupled electrochemical heating temperature, and 1D PEMWE polarization with loss breakdown](docs/images/comsol-electrolyzer-multiphysics.png)

COMSOL 6.4.0.293 water electrolyzer showcase: 2D staggered rib-channel cell (`SecondaryCurrentDistribution` + `HeatTransfer` coupled via `ElectrochemicalHeating` at 2.0 V, 333.15 K) and 1D PEMWE (`WaterElectrolyzer`, 1.45–2.05 V) polarization & overpotential breakdown.

[Run example 14](examples/14_electrolyzer_showcase_3d.py) · [Run example 13 (PEM1D / Alkaline2D / SCD+Thermal)](examples/13_electrolyzer_polarization.py)

[Live checks and polarization CSVs](docs/verification/electrolyzer.md) · [3D current balance](docs/verification/electrolyzer/rib3d.csv)

**Prompts for a coding agent with this checkout and a licensed workstation**

> Follow example 14 in live COMSOL 6.4. Build the 6 × 8 × 2.4 mm electrolyte. Inspect the central top anode, two bottom cathodes and three cooled patches. Couple secondary current distribution to heat transfer via electrochemical heating. Solve at 2.0 V with cooling at 333.15 K. Integrate both electrode currents, report imbalance and peak temperature, and save the MPH, CSVs and high-resolution figures. Stop if live solving is unavailable.

> Run example 13 live for 1D PEM and 2D alkaline electrolysis from 1.50 to 2.00 V in 0.10 V steps. Save curves and CSVs in separate directories. Check PEM ohmic drop and alkaline current balance.

The 3D cell represents ribs and channels through boundary conditions. Flow and bubbles are outside the model. Hydrogen flux is a Faraday-law estimate without experimental calibration.

### 16 additional steady-state cases

**15 of 16 cases** met tolerance across heat conduction, electrostatics, cantilever bending and thermal expansion. The 36-element beam missed the 3% limit with **3.44%** displacement error. Refining it to 421 elements reduced that error to **0.67%**.

<picture>
  <source media="(max-width: 700px)" srcset="docs/images/beam-check-compact.svg">
  <img src="docs/images/beam-check.svg" width="100%" alt="At the same load, the tip errors for 36, 88, 128 and 421 elements were 3.44%, 0.95%, 0.90% and 0.67%.">
</picture>

The chart compares four meshes at the same load. A fifth beam case checked whether halving the load halved the displacement.

[Methods](docs/verification/comsol-64-windows.md) · [All cases CSV](docs/verification/cases.csv) · [Repeatability hashes](docs/verification/repeatability.csv)

<details>
<summary><strong>Thermal expansion</strong> · Temperature, displacement and the analytical reference</summary>

<a name="comsol-64-benchmark"></a>

<p align="center">
  <a href="docs/images/thermal-bar-temperature.png"><img src="docs/images/thermal-bar-temperature.png" width="49%" alt="Aluminum bar temperature (K)"></a>
  <a href="docs/images/thermal-bar-displacement.png"><img src="docs/images/thermal-bar-displacement.png" width="49%" alt="Aluminum bar displacement (µm)"></a>
</p>

The 100 × 20 × 20 mm aluminum bar has a fixed end at 300 K and a free end at 400 K. Calculated temperatures span 300.000–399.993 K. Mean axial tip displacement was **115.069 µm** against a 115.000 µm 1D reference. Peak displacement magnitude was 118.139 µm. Two stdio runs and one HTTP run produced byte-identical axial displacement CSVs.

[Temperature slice](docs/images/coupled_temperature.png) · [Displacement slice](docs/images/coupled_displacement.png) · [Axial field CSV](docs/verification/thermal-expansion-100k.csv) · [Source](examples/04_coupled_thermal_expansion_3d.py)

```bash
python examples/04_coupled_thermal_expansion_3d.py --live --output-dir outputs/bench04
```

</details>

<a id="chip-inspect"></a>

### What changes when two faces are missed?

In example 07 a partition splits each end of a silicon die. The first run missed a circular patch on both the fixed-temperature base and the heated top. Selecting both complete faces reduced the number of nodes above **0.001 K** error from **7,136 to zero**.

**How 0.6.0 catches the omission**　Example 07 asks `boundary_inspect` for two patches at `z_max` covering 3,600 µm². Passing just one patch to `boundary_add` fails before creating the load. The same check protects the base. COMSOL 6.4 returned `[3, 8]` at the base and `[4, 9]` at the top on rerun. Inspect each new geometry for its own IDs.

<picture>
  <source media="(max-width: 700px)" srcset="docs/images/chip-residual-compact.webp">
  <img src="docs/images/chip-residual.webp" width="100%" alt="Absolute temperature error on the top of the die before and after selecting both complete faces. Each run contains 24,673 nodes.">
</picture>

Both maps use the same square-root color scale. Dark rings mark the circular patch. Colors show absolute error on the top face against the full-face analytical solution. Counts cover all nodes. The boundary conditions changed between runs. Both domains use silicon, with no copper or contact resistance. The maximum absolute error fell from **0.01476 K** to **0.000005 K**.

[Run the example](examples/07_chip_tsv_thermal.py) · [Boundary IDs and reference](docs/verification/field-results.md#split-chip-faces) · [Partial CSV](docs/verification/chip-partial.csv.gz) · [Complete CSV](docs/verification/chip-full.csv.gz)

<details>
<summary><strong>Which solution is 10 Hz?</strong> · Stationary and frequency results in one model</summary>

After two studies on a steel beam, the default dataset still pointed to the stationary solution. The following tags apply to this run.

| Case | Dataset | Index | Peak displacement (µm) |
| --- | --- | ---: | ---: |
| Static | `dset1` | 1 | 5.063538 |
| **10 Hz** | **`dset2`** | **1** | **5.063729** |
| 20 Hz | `dset2` | 2 | 5.064302 |

Inspect the actual tags with `model_manage(action="inspect")`. Here, pass `dataset_tag="dset2"` and `solution_index=1` to both `field_evaluate` and `result_export`. The 10 Hz CSV peak matched the selected value within a relative tolerance of 10⁻⁷. This checks result selection and export. Dynamic accuracy requires a separate test.

[Selection steps and live record](docs/verification/field-results.md#two-studies-in-one-model)

</details>

<details>
<summary>Temperature response in nonisothermal flow</summary>

[Nonisothermal flow](docs/verification/multiphysics.md#nonisothermal-flow-and-acoustics) — as the inlet went from rest to 1 µm/s, the same probe fell from 305.034 K to 304.429 K. Peak speed was 1.658 µm/s.

</details>

<a name="18-mcp-tools-overview"></a>

## Tools and resources

<details>
<summary>34 MCP tools by modeling step</summary>

| Category | Tools |
| :--- | :--- |
| **Diagnostics &amp; Model** | `comsol_doctor` · `model_create` · `model_manage` (`open` / `save` / `close` / `list` / `inspect` / `inspect_file` / `export_script` / `export_java` / `upload_mph` / `download_mph`) |
| **Domain Fast Paths** | `electrolyzer_build` · `electrolyzer_analyze` · `air_cathode_build` · `air_cathode_analyze` · `pv_module_build` · `pv_module_analyze` · `electrostatic_force_build` · `electrostatic_force_analyze` · `electromagnetics_build` · `electromagnetics_analyze` · `lithium_plating_build` · `lithium_plating_analyze` · `ultrasonic_ndt_build` · `ultrasonic_ndt_analyze` |
| **Parameters &amp; Geometry** | `param_set` · `geom_add_primitive` (incl. 1D `Interval`) · `geom_operation` · `geom_build` (domains + boundaries catalog) |
| **Physics &amp; Materials** | `selection_create` · `material_define` (39 built-in presets incl. `pzt_5h`, `acrylic_pmma`, `carbon_steel`, `alumina_epoxy`, `tungsten_epoxy`, `annealed_copper`, `soft_iron`, `electrical_steel`, `ndfeb_magnet`, `lithium_metal`, `li_pf6_ec_emc`, `nmc_cathode`, `polysilicon`, `silicon_nitride`, `silicon_dioxide`, `solar_glass`, `eva`, `poe`, `tedlar_backsheet`, `aluminum_6063`, `silicone_adhesive`, `nafion_117`, `koh_30wt`) · `physics_add` (incl. `Shell`, `LayeredShell`, `InductionCurrents`, `ElectromagneticWaves`, `ElectrodepositionSecondary`, `ElectrodepositionTertiaryNP`, `ElasticWavesTimeExplicit`, `PressureAcousticsTimeExplicit`, `TransientPressureAcoustics`) · `boundary_inspect` · `boundary_add` (supports `parent_feature` sub-feature edits &amp; dim-aware structural/ES/wave aliases) · `multiphysics_add` (incl. Moving Mesh, `ElectromechanicalForces`, `PiezoelectricEffectTimeExplicit`, `AcousticStructureBoundaryTimeExplicit`, `VectorBase`, `AbsorbingLayer`, `PML`) |
| **Mesh &amp; Solve** | `mesh_build` (`FreeTet`/`FreeTri`/`Edge`, 3D `swept` hexahedra, 2D `mapped`) · `model_preflight_check` · `study_solve` (sync/async, multi-step `steps`, `auxiliary_sweep`, `geometric_nonlinearity`, `ModeAnalysis`), `job_status` |
| **Post-Processing** | `field_evaluate` (nodal stats &amp; nearest-node probes), `field_integrate` (line/surface/volume integrals, averages, domain/boundary `max`/`min` extrema, point &amp; global evals), `result_export` (1D profile / 2D slice PNG, COMSOL `native_png`, or CSV) — all accept `dataset_tag` &amp; 1-based `solution_index` |

</details>

<details>
<summary>7 resources, 2 model URI templates and 9 prompts</summary>

| URI or template | Purpose |
| --- | --- |
| `comsol://api/capabilities` | Release selectors, coupling bindings, and benchmark coverage |
| `comsol://api/verified-tags/6.4` | Legacy API tag registry with version notes |
| `comsol://guides/remote-hpc-slurm` | SSH / Slurm |
| `comsol://guides/live-gui-session` | Guide for sharing a live COMSOL Desktop GUI session (`--comsol-port`) |
| `comsol://knowledge/physics-guides` | Recipes for Heat Transfer, Solid Mechanics, Shell/PV Laminates, Thermal Expansion, Electrostatics, Electromagnetics, Laminar Flow, Acoustics, Ultrasonic NDT, Wave Optics, SOFC, Water Electrolyzers, Lithium Plating/Dendrites, PDEs |
| `comsol://knowledge/troubleshooting` | Top COMSOL 6.4 / MPh / JPype failure modes and exact fixes |
| `comsol://knowledge/best-practices` | Verification-first simulation checklist |
| `comsol://model/{model_id}/tree` | Live structured model tree JSON |
| `comsol://model/{model_id}/script` | Live standalone Python (`mph`) script |

**Prompts**　`guided_simulation_workflow` · `troubleshoot_comsol_issue` · `electrolyzer_simulation_workflow` · `air_cathode_simulation_workflow` · `pv_module_load_workflow` · `electrostatic_force_workflow` · `electromagnetics_workflow` · `lithium_plating_workflow` · `ultrasonic_ndt_workflow`

</details>

<a name="comsol-version-compatibility--community"></a>

## Versions and reproduction

[Changelog](CHANGELOG.md) · [Boundary selection migration](docs/verification/field-results.md#boundary-inspection)

Live numerical evidence covers **COMSOL 6.4.0.293 on Windows**. Versions 6.1–6.3 have offline checks for version selection, mismatches and Mock workflows. Time-explicit fluid–solid `AcousticStructureBoundaryTimeExplicit` and `PiezoelectricEffectTimeExplicit` are live-verified in COMSOL 6.4 (alongside frequency-domain `AcousticStructureBoundary` via `piezoacoustic_transducer.mph`; see [ultrasonic verification](docs/verification/ultrasonic-ndt.md)).

<details>
<summary>Select a COMSOL release and run the tests</summary>

`doctor`, `serve`, and the verification scripts accept `--comsol-version` (`6.1`, `6.2`, `6.3`, `6.4`, or `auto`, overriding `COMSOL_MCP_COMSOL_VERSION`). Start a new process to switch versions. The server rejects missing or mismatched releases.

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
comsol-mcp serve --comsol-version 6.4 --session client-server
```

<a name="tests"></a>

The `v1.0.0` release passes 238 offline unit and Mock integration tests (`1 skipped`), `ruff`, and `mypy`, alongside 24 COMSOL 6.4 live integration tests on a licensed Windows workstation. Run the following commands individually from source.

```bash
# Offline unit + full 34-tool Mock E2E tests (runs in GitHub Actions CI across Python 3.10-3.14)
pytest tests/unit tests/integration_mock -v

# Live COMSOL 6.4 E2E tests (Heat Transfer, Solid Mechanics, Electrostatics, Thermal Expansion, Flow, Study Selection)
pytest -m live_comsol tests/integration_live -v

# End-to-end numerical verification matrix (saves analytical comparisons, MCP records, nodal CSVs, and .mph files)
python examples/05_live_verification_matrix.py --output-dir outputs/live-verification
```

The matrix includes a deliberately coarse beam mesh and reports each case against its tolerance. It exits with a nonzero status if any case misses its tolerance. Use `--case` to repeat a selected case in a fresh session.

</details>

<a name="supported-multiphysics-gallery"></a>

<details>
<summary>More illustrations from Python and SciPy</summary>

These illustrations use Python and SciPy. For measured solver outputs, see [live results](#live-verification-results).

![Illustrative 2x2 multiphysics gallery showing thermal TSV conduction, micro-electrode electrostatics, microchannel laminar flow, and acoustic resonator fields](docs/images/multiphysics-showcase.png)

![Illustrative 3D thermal surface and finite-element structural vibration mode shapes](docs/images/multiphysics-3d-modes.png)

</details>

## Community and citation

If comsol-mcp helps you, please give it a ⭐ **Star** on [GitHub](https://github.com/lesong521-cell/COMSOL-MCP).

[Releases](https://github.com/lesong521-cell/COMSOL-MCP/releases) · [Compatibility reports](https://github.com/lesong521-cell/COMSOL-MCP/discussions/2) · [Contributing](CONTRIBUTING.md) · [Related projects (Chinese)](docs/research/comsol-projects.zh.md) · [Launch discussion](https://github.com/lesong521-cell/COMSOL-MCP/discussions/1)

### Ecosystem & Discovery

[Official MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.lesong521-cell%2Fcomsol-mcp/versions/latest) · [Glama](https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp) · [getmcpindex](https://getmcpindex.com/s/io-github-lesong521-cell-comsol-mcp) · [MCP Radar](https://mcp.liqiwa.com/s/lesong521-cell--COMSOL-MCP.html) · [TensorBlock (merged listing)](https://github.com/TensorBlock/awesome-mcp-servers/pull/9304) · [mcprush](https://mcprush.com/lesong521-cell/comsol-mcp)

The [M8ven report](https://m8ven.ai/mcp/lesong521-cell/comsol-mcp) lists the Git commit and date of the review. Before connecting, compare that commit with your version and read the [security policy](SECURITY.md).

[![M8ven Score](https://m8ven.ai/badge/mcp/lesong521-cell-comsol-mcp-px38g8?v=c00f414fdae9e816042861af189addd6)](https://m8ven.ai/mcp/lesong521-cell-comsol-mcp-px38g8?s=readme)
[![Listed on MCP Servers](https://mcpservers.org/badge.svg)](https://mcpservers.org/servers/lesong521-cell/comsol-mcp)

<a href="https://mcprush.com/lesong521-cell/comsol-mcp"><img width="380" height="200" src="https://mcprush.com/badge/comsol-mcp/card.svg" alt="COMSOL MCP server" loading="lazy" /></a>

The [independent mcpcost probe](https://mcpcost.ulehla.dev/s/io.github.lesong521-cell/comsol-mcp) detected 32 tools over stdio in the v0.9.0 PyPI package (23,647 tokens in Claude Opus 5.5, probed 2026-12-25).

Use **Cite this repository** on GitHub or see [CITATION.cff](CITATION.cff). Released under the [MIT license](LICENSE).
