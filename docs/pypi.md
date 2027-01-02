# comsol-mcp

<!-- mcp-name: io.github.lesong521-cell/comsol-mcp -->

Build, solve, and inspect COMSOL Multiphysics models from Codex, Claude Code, Claude Desktop, Cursor, or OpenCode. Try the complete workflow without COMSOL using the Mock backend (`uvx comsol-mcp serve --backend mock` or Docker `ghcr.io/lesong521-cell/comsol-mcp`), inspect `.mph` archives offline (`comsol-mcp inspect model.mph`), or attach to a live COMSOL Desktop session (`--comsol-port 2036`).

Want to see a result before setting up an AI client? [Run the standalone Mock heat demo](https://github.com/lesong521-cell/COMSOL-MCP#quick-start) ([中文步骤](https://github.com/lesong521-cell/COMSOL-MCP/blob/main/README_ZH.md#快速开始)). It exports a temperature PNG and CSV from synthetic data without Codex or a COMSOL installation. The commands below install, check, or register the server; they do not run the demo.

```bash
python -m pip install comsol-mcp
comsol-mcp doctor --backend mock
codex mcp add comsol-mock -- uvx comsol-mcp serve --backend mock
```

On a workstation with a licensed COMSOL installation, install `comsol-mcp[comsol]` and run `comsol-mcp doctor --check-live`.

## What changed in 1.0.0

Promoted `comsol-mcp` to **Production/Stable (`1.0.0`)** with the frozen **34-tool, 7-resource, 2-template, 9-prompt** MCP contract and **39 built-in material presets**, accurate MCP `serverInfo.version` reporting, Python 3.10–3.14 CI coverage, and refreshed `SPEC.md`, `SECURITY.md`, `CONTRIBUTING.md`, and Codex `SKILL.md`. Added COMSOL 6.4-verified ultrasonic NDT simulation (`ultrasonic_ndt_build`, `ultrasonic_ndt_analyze`, `ultrasonic_ndt_workflow`) covering pulse-echo flaw ToF (`15.71 mm` vs `15.00 mm`), coupled PZT-5H piezoelectric radiation (`5.87e-16`/`1.46e-16` wave-speed accuracy), 45° angle-beam shear refraction (`44.80°`, `2.69×` ray selectivity), water-aluminum immersion coupling (`+ 0 m/s` uncoupled control), Rayleigh-Lamb `ModeAnalysis` dispersion (A0 `0.0042%`, S0 `0.00015%` max err), and fresh solve of official `piezoacoustic_transducer.mph`, with 7 guarded COMSOL 6.4 API traps and 7 unmodified native PNG renders. See [Ultrasonic NDT verification](https://github.com/lesong521-cell/COMSOL-MCP/blob/v1.0.0/docs/verification/ultrasonic-ndt.md).

## What changed in 0.9.0

Added COMSOL 6.4-verified electromagnetics (`electromagnetics_build`, `electromagnetics_analyze`, `electromagnetics_workflow`), lithium crystallization/plating & dendrite growth (`lithium_plating_build`, `lithium_plating_analyze`, `lithium_plating_workflow`), and native COMSOL raw PNG export (`result_export(..., format="native_png")`) — now **32 MCP tools, 8 prompts, and 34 material presets**. Live COMSOL 6.4.0.293 benchmarks cover 2D parallel wires (`0.283%` Ampere force error), 2D axisymmetric induction heating (`6.06e-12` explicit `2*pi*r` energy balance, `0 W` omitted-`AmperesLawSolid` control), 3D WR-90 RF cavity (`9.272657 GHz`, `0.0058%` err; `Q = 7769.73`, `0.0030%` err), 2D DC vs pulse-reverse Li dendrite growth (`+0.149 µm` vs `-0.311 µm` leveling, static `dy = 0`), 2D binary LiPF₆ tertiary current distribution (`12.74%` Li⁺ depletion), and 1D Sand's depletion onset (`1.15%` max err), archived with 10 unmodified native COMSOL PNGs. See [Electromagnetics](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.9.0/docs/verification/electromagnetics.md) and [Lithium plating](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.9.0/docs/verification/lithium-plating.md).

## What changed in 0.8.6

Published pure-white native COMSOL 6.4.0.293 electrostatic/MEMS showcase renders (`es-cantilever-slices-native.png`, `es-rf-switch-native.png`, `es-cap-pressure-native.png`) alongside the full electrostatic force, Moving Mesh, and MEMS pull-in workflow introduced in `0.8.4` (`electrostatic_force_build`, `electrostatic_force_analyze`, `electrostatic_force_workflow`; 28 tools, 6 prompts, 8 guarded COMSOL 6.4 API traps). See [Example 20 and live COMSOL 6.4 results](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.8.6/docs/verification/electrostatic-force.md).

## What changed in 0.8.4

Added COMSOL 6.4-verified electrostatic force, Moving Mesh, and MEMS pull-in simulation (`electrostatic_force_build`, `electrostatic_force_analyze`, `electrostatic_force_workflow`; 28 tools, 6 prompts) covering 3D parallel-plate 4-way force cross-checks (air and `SiO2` dielectric), 3D coupled cantilever actuation with Moving Mesh negative control, and 2D fold-bifurcation pull-in continuation (`63.3738 V` vs official `63.4868 V`, `0.178%` err). Core upgrades guard 8 live-discovered COMSOL 6.4 Java API traps (`defineAllFrames(True)` + 2-arg `DeformingDomain`, read-only `ElectromechanicalForces` selection, `ChargeConservationSolid` for dielectric gaps, `es.dnTz` vs silent `es.unTz=0`, `es.intWe`, `GlobalEquations` at `dim=-1`, and warm-started `FullyCoupled` with `dtech="hnlin"`). See [Example 20 and live COMSOL 6.4 results](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.8.4/docs/verification/electrostatic-force.md).

## What changed in 0.8.3

Added IEC 61215 photovoltaic (PV) module mechanical load simulation (`pv_module_build`, `pv_module_analyze`, `pv_module_load_workflow`) covering single glass plates, 5-layer glass-backsheet and dual-glass POE laminates, and 3D Aluminum 6063-T6 framed 4-clamp modules. Core upgrades include structured 3D swept hexahedral meshing (`mesh_build(method="swept")`), domain/boundary scoped extrema (`field_integrate(operation="max"|"min")`), `study_solve(geometric_nonlinearity=...)`, verified COMSOL 6.4 `Shell`/`LayeredShell`/`SolidMechanics` feature tags, and 6 PV material presets. See [Example 19 and live COMSOL 6.4 results](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.8.3/docs/verification/pv-module-load.md).

## What changed in 0.8.2

[Example 18](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.8.2/docs/verification/industrial.md) runs three licensed COMSOL 6.4 tutorials over MCP and exports native plots for a motor, a turbine stator and a disc brake. The guide includes separate disc and pad temperatures and an unresolved comparison with the tutorial. The [5 V actuator](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.8.2/docs/verification/actuator.md) shows four coupled fields. Use the source checkout for the examples.

## Remote workflows in 0.8.0

Run COMSOL on a remote Linux cluster from a local MCP client. Start with `comsol-mcp hpc init --ssh-target user@login --remote-workdir /scratch/user/comsol --scheduler slurm --output hpc.toml --check`. The [SSH and Slurm guide](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.8.0/docs/verification/remote-hpc-slurm.md) covers checkpoint reuse, file transfers, and persistent sessions. Windows COMSOL 6.4 tests cover headless login, solve and reload. Slurm scheduling used mocks. New examples cover electrothermal actuation and air cathode mass transport.

## What changed in 0.7.0

Build PEM and alkaline cells, integrate electrode currents with `field_integrate` and inspect coupled heating. The [3D example and live exports](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.7.0/docs/verification/electrolyzer.md) include the current balance, temperature field and reproduction steps.

## What changed in 0.6.1

Inspect the flow and solid bindings, coupling direction and selected boundary count in an existing fluid–structure model. [Example 12](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.6.1/docs/verification/fsi.md) uses the installed COMSOL 6.4 MEMS tutorial with its preconfigured moving mesh.

## What changed in 0.6.0

Call `boundary_inspect` before applying numbered boundary conditions. Pass its `inspection_id` and the selected IDs to `boundary_add`. All MCP boundary calls now require explicit selection. [Example 07 and migration guide](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.6.0/docs/verification/field-results.md#boundary-inspection) show how two small missing patches affected 7,136 nodes, how to check the total area and how to verify what COMSOL selected.

## Earlier capabilities

Choose a COMSOL installation with `--comsol-version` and select the study dataset and sample for field queries and exports. For example, after solving a stationary study and a frequency sweep, you can [export just the 10 Hz result](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.5.0/docs/verification/field-results.md).

The live backend can export native Java model source. The [Joule heating benchmark](https://github.com/lesong521-cell/COMSOL-MCP/blob/v0.5.0/docs/verification/multiphysics.md) compares three voltages against analytical profiles. Live numerical checks cover COMSOL 6.4 on Windows. Versions 6.1–6.3 have offline coverage.

On Windows with COMSOL 6.4.0.293, 15 of 16 live cases met their stated tolerances across heat conduction, electrostatics, cantilever bending, and thermal expansion. The coarsest cantilever mesh had a 3.44% tip-displacement error against a 3% tolerance.

[GitHub and demo](https://github.com/lesong521-cell/COMSOL-MCP) · [中文文档](https://github.com/lesong521-cell/COMSOL-MCP/blob/main/README_ZH.md) · [Live verification and reproducible results](https://github.com/lesong521-cell/COMSOL-MCP/blob/main/docs/verification/comsol-64-windows.md)
