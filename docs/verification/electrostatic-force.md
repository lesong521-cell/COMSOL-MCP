# Electrostatic force, Moving Mesh & MEMS pull-in simulation (`Electrostatics` + `SolidMechanics` + `ElectromechanicalForces`)

[中文说明](#中文说明) · [Parallel-Plate 4-Way CSV](es-parallel-plate.csv) · [SiO2 Dielectric CSV](es-parallel-plate-sio2.csv) · [Virtual-Work & Mesh Checks CSV](es-parallel-plate-checks.csv) · [3D Cantilever CSV](es-cantilever-3d.csv) · [No-Moving-Mesh Control CSV](es-cantilever-no-moving-mesh.csv) · [Official Cantilever CSV](es-cantilever-official.csv) · [2D Pull-In CSV](es-pull-in-2d.csv) · [Voltage-Sweep CSV](es-pull-in-2d-voltage-sweep.csv)

All three electrostatic-force topologies (`es_parallel_plate_3d`, `es_cantilever_3d`, and `es_pull_in_2d`) build and solve via `electrostatic_force_build` and `electrostatic_force_analyze` (or standalone `examples/20_electrostatic_force.py`). They automatically configure `comp.defineAllFrames(True)`, 2-argument Moving Mesh nodes (`DeformingDomain`, `Symmetry`), `DomainTerminal`, `ForceCalculation`, optional `ChargeConservationSolid` for dielectric gaps ($\varepsilon_r \neq 1$), `ElectromechanicalForces`, and `GlobalEquations` + `FullyCoupled` warm-started displacement control for fold-bifurcation pull-in tracking.

Recorded live runs used Windows, COMSOL 6.4.0.293, MPh 1.4.0, Python 3.14.2 and four solver cores in `client-server` mode on 2026-12-19.

![COMSOL 6.4 native 3D electrostatically actuated cantilever displacement at 6.1 V (10x deformed, SpectrumLight colormap)](../images/es-cantilever-3d-native.png)

![COMSOL 6.4 native 2D biased MEMS resonator pull-in peak displacement at Vpi = 63.49 V, vrel = -0.37](../images/es-pull-in-2d-native.png)

![comsol-mcp 2D pull-in verification dashboard showing fold-bifurcation Vdc vs vrel curve, electrostatic force, electric energy, and peak von Mises stress](../images/es-pull-in-dashboard.png)

Pure-white native COMSOL 6.4.0.293 renders solved from the local MEMS Module tutorials (`electrostatically_actuated_cantilever.mph`, `rf_mems_switch.mph`, and `capacitive_pressure_sensor.mph`):

<p align="center">
  <a href="../images/es-cantilever-slices-native.png"><img src="../images/es-cantilever-slices-native.png" width="32%" alt="3D electrostatic cantilever multi-slice moving mesh displacement"></a>
  <a href="../images/es-rf-switch-native.png"><img src="../images/es-rf-switch-native.png" width="32%" alt="3D RF MEMS switch snap-down displacement"></a>
  <a href="../images/es-cap-pressure-native.png"><img src="../images/es-cap-pressure-native.png" width="32%" alt="3D capacitive pressure sensor diaphragm displacement"></a>
</p>

## Reproduce

Use the source checkout on a workstation with COMSOL Multiphysics 6.4 and the MEMS / AC/DC Modules licensed:

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
python examples/20_electrostatic_force.py --live --mode parallel_plate_4way --output-dir outputs/es_pp
python examples/20_electrostatic_force.py --live --mode parallel_plate_dielectric --output-dir outputs/es_pp_sio2
python examples/20_electrostatic_force.py --live --mode cantilever_3d --output-dir outputs/es_cant
python examples/20_electrostatic_force.py --live --mode cantilever_no_moving_mesh --output-dir outputs/es_cant_nomm
python examples/20_electrostatic_force.py --live --mode pull_in_2d --output-dir outputs/es_pull_in
python examples/20_electrostatic_force.py --live --mode pull_in_2d_voltage_sweep --output-dir outputs/es_pull_in_vsweep
```

For license-free execution over a real MCP stdio subprocess:

```bash
python examples/20_electrostatic_force.py --backend mock --mode pull_in_2d --mcp-stdio --output-dir outputs/mock_es_pull_in
```

## Live verification results (COMSOL 6.4.0.293)

### 1. 3D Parallel-plate 4-way force cross-check & dielectric scaling

| Case | Gap & $\varepsilon_r$ | Sweep (V) | Max `ForceCalculation` err | Max `es.dnTz` err | Max `solid.RFz` balance err | `es.unTz` trap (N) |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `parallel_plate_4way` | 10 µm, air ($\varepsilon_r = 1.0$) | 2 → 50 (5 pts) | **`7.09e-10`** | **`7.09e-10`** | `5.58e-6` | **`0.0`** |
| `parallel_plate_dielectric` | 10 µm, SiO₂ ($\varepsilon_r = 3.9$) | 2 → 50 (5 pts) | **`1.37e-9`** | **`1.37e-9`** | `9.43e-7` | **`0.0`** |
| Virtual-work FD ($\Delta g = \pm 0.5\text{ }\mu\text{m}$) | 9.5 / 10.0 / 10.5 µm | 10 V | `-0.044382 µN` vs `-0.044271 µN` | `0.251%` err ($(\Delta g/g)^2 = 0.25\%$) | — | — |
| Swept mesh layers (1 vs 6) | 10 µm, air | 10 V | `2.260e-10` (1L) / `2.265e-10` (6L) | — | — | — |

At `10 V`, exact analytical values are $F_z = -0.04427094\text{ }\mu\text{N}$, $C = 8.854188\text{ fF}$, and $W_e = 0.442709\text{ pJ}$. Adding `SiO2` ($\varepsilon_r = 3.9$) scaled $F_z$, $C_{11}$, and `es.intWe` by exactly `3.9000×` once `ChargeConservationSolid` replaced the default `FreeSpace` feature.

### 2. 3D Electrostatically actuated cantilever vs. official tutorial & negative control

| Bias $V_0$ (V) | `comsol-mcp` coupled (`µm`) | `comsol-mcp` no moving mesh (`µm`) | Official `.mph` (`µm`) | `comsol-mcp` `es.C11` (fF) | Official `es.C11` (fF) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1.0 | `-0.01100` | `-0.01092` | `-0.01204` | `18.545` | `18.041` |
| 3.0 | `-0.10555` | `-0.09826` | `-0.11534` | `18.836` | `18.354` |
| 5.0 | `-0.35155` | `-0.27294` | `-0.38334` | `19.683` | `19.270` |
| 6.0 | `-0.65984` | `-0.39303` | `-0.73884` | `20.985` | `20.800` |
| 6.1 | **`-0.72919`** | **`-0.40624`** (-44.3%) | **`-0.85786`** | **`21.322`** | **`21.426`** |

- **Negative control (missing `DeformingDomain`)**: `model_preflight_check` automatically flags the missing Moving Mesh domain. Without it, `es.C11` remains frozen at `18.512 fF` across `1.0 → 6.1 V`, underpredicting `6.1 V` tip deflection by **44.3%** (`-0.406 µm` vs `-0.729 µm`) and peak stress by **40.8%** (`2.80 MPa` vs `4.68–4.72 MPa`).
- **Scope note on cantilever mesh discrepancy**: At `6.1 V`, `es.C11` matches the official tutorial within `0.48%` (`21.322` vs `21.426 fF`), while our `FreeTet` beam deflection (`-0.729 µm` normal / `-0.728 µm` fine) sits `15.0%` stiffer than the official structured mapped+swept hexahedral model (`-0.858 µm`; `8.7%` stiffer at `1.0 V`). Because `6.1 V` lies close to pull-in instability, thin-beam (`L/t = 150`) bending stiffness strongly amplifies near $V_{\text{pi}}$; a structured swept hex mesh is planned to close this gap further.

### 3. 2D Biased MEMS resonator pull-in fold bifurcation

| Method | Peak bias $V_{\text{pi}}$ (V) | Critical `vrel` | Unstable post-pull-in branch tracked? | Solve time |
| --- | ---: | ---: | --- | ---: |
| Official `biased_resonator_2d_pull_in.mph` | `63.4868` | `-0.370` | Yes (`-0.30 → -0.45`) | `54.6 s` |
| **`comsol-mcp` `es_pull_in_2d` (2-step warm start + `FullyCoupled`)** | **`63.3738`** (**0.178% err**) | **`-0.370`** | **Yes (`-0.05 → -0.45`, 15 pts)** | **`35 s`** |
| `comsol-mcp` `voltage_sweep` (`10 → 63 V`) | `63.0` (max tested) | `-0.3265` | No (pre-pull-in branch only) | `~18 s` |

### COMSOL 6.4 electrostatic/electromechanical API traps discovered & auto-guarded

Live probing against COMSOL 6.4.0.293 uncovered **8 silent or fatal Java API traps** that are now guarded in `registry.py`, `couplings.py`, `preflight.py`, `live.py`, `codegen.py`, and `java_codegen.py`:

1. **Moving Mesh creation**: Requires `comp.defineAllFrames(True)` followed by **2-argument** `comp.common().create(tag, "DeformingDomain")` / `"Symmetry"` (3-argument with `"geom1"` throws unknown model `'geom1'`).
2. **`ElectromechanicalForces` read-only selection & keys**: Bind `Solid_physics` and `Electrostatics_physics` (not `Structure_physics`). Do **not** call `mp.selection().set(...)`; COMSOL auto-derives the intersection and throws `不可编辑选择` otherwise.
3. **Default `FreeSpace` ignores material $\varepsilon_r$**: Adding a dielectric material (`eps_r = 3.9`) still yields `eps_r = 1.0` (`74.4%` error) unless `ChargeConservationSolid` (`epsilonr_mat="userdef"`, `epsilonr=...`) overrides `FreeSpace` on the gap domain.
4. **Surface Maxwell stress side trap**: On air-solid interfaces, `es.dnTz` returns the exact electrostatic force (`7.09e-10` error), whereas `es.unTz`, `up(es.dnTz)`, and `down(es.dnTz)` silently return **`0.0 N`**.
5. **Global electric energy**: Must evaluate `es.intWe` (`EvalGlobal("es.We")` fails because `es.We` is energy density $\text{J/m}^3$).
6. **Zero-bias terminal singularity**: Setting `V0=0` on `DomainTerminal` yields `es.C11 = NaN` (`0/0`); read capacitance from the driven terminal (`V0 != 0`) or `2 * es.intWe / V^2`.
7. **`GlobalEquations` entity dimension**: Must be created with `dim = -1` (global), not `dim = 0`. `LiveBackend` and `java_codegen` now auto-route `GlobalEquations` to `-1`.
8. **Pull-in solver coupling**: COMSOL 6.4's default `Segregated` solver hits a zero Jacobian (`NaN` in `comp1.spatial.u/v`) on `GlobalEquations` `Vdc`. Official `biased_resonator_2d_pull_in.mph` and `electrostatic_force_analyze` use a 2-step warm start (`35 V` fixed voltage -> re-enable `ge1`) with **`FullyCoupled`** + damped Newton (`dtech="hnlin"`).

## 中文说明

三个静电力与机电耦合拓扑（`es_parallel_plate_3d`、`es_cantilever_3d`、`es_pull_in_2d`）均可通过 `electrostatic_force_build` + `electrostatic_force_analyze` 两步 MCP 工具（或 `examples/20_electrostatic_force.py`）自动配置 `comp.defineAllFrames(True)`、两参数动网格（`DeformingDomain` / `Symmetry`）、`DomainTerminal`、`ForceCalculation`、介电域 `ChargeConservationSolid`、`ElectromechanicalForces` 以及用于折叠分岔追踪的 `GlobalEquations` + `FullyCoupled` 两步暖启动。以上真机数据于 2026-12-19 在 Windows 平台实测采集（COMSOL 6.4.0.293、MPh 1.4.0、Python 3.14.2、四核 `client-server` 模式）。

- **3D 平行板四路静电力交叉验证**：空气隙（10 µm，2 → 50 V 五档）`ForceCalculation`（`es.Forcez_plate`）与解析解误差仅 **`7.09e-10`**，空气侧麦克斯韦应力积分 `es.dnTz` 误差 **`7.09e-10`**，力学支反力 `solid.RFz` 平衡误差 **`5.58e-6`**，同时复现 `es.unTz` 静默归零陷阱（`0.0 N`）；加入 `SiO2`（$\varepsilon_r = 3.9$）并补充 `ChargeConservationSolid` 后误差 **`1.37e-9`**，力、电容与能量精确放大 **`3.9000` 倍**；中心差分虚功法（$\Delta g = \pm 0.5\text{ }\mu\text{m}$）得 `-0.044382 µN`（误差 `0.251%`，与截断阶 $(\Delta g/g)^2 = 0.25\%$ 吻合）；扫掠网格 1 层与 6 层误差均在 `2.26e-10`。
- **3D 静电驱动悬臂梁与动网格负对照**：完整耦合模型在 `6.1 V` 下位移 `-0.7292 µm`、`es.C11 = 21.322 fF`（与官方模型 `21.426 fF` 偏差仅 **`0.48%`**）；漏加 `DeformingDomain` 时 preflight 自动告警，电容被死锁在 `18.512 fF`，`6.1 V` 位移仅 `-0.4062 µm`（低估 **`44.3%`**）。需要如实说明：当前 `es_cantilever_3d` 采用 `FreeTet` 网格，在 `L/t = 150` 薄梁靠近吸合失稳区处偏硬（`-0.729 µm` vs 官方扫掠六面体 `-0.858 µm`，差 `15.0%`；`1.0 V` 处差 `8.7%`），后续可改为结构化扫掠六面体进一步缩小偏差。
- **2D MEMS 谐振器吸合电压折叠分岔（Pull-In）**：采用两步暖启动（35 V 恒压预解 → 启用 `GlobalEquations` + `FullyCoupled` + `dtech="hnlin"` 阻尼牛顿），35 秒内完整追踪 `-0.05 → -0.45`（含失稳后半支）共 15 个点，精准捕获吸合拐点 **`Vpi = 63.3738 V @ vrel = -0.370`**，与 COMSOL 6.4 官方 `biased_resonator_2d_pull_in.mph`（`63.4868 V @ vrel = -0.370`）相对误差仅 **`0.178%`**。
