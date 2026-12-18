# PV module mechanical load simulation (`SolidMechanics` + swept hexahedra + geometric nonlinearity)

[中文说明](#中文说明) · [Navier Glass CSV](pv-navier-glass.csv) · [Linear Control CSV](pv-laminate-linear.csv) · [Laminate 5400 Pa CSV](pv-laminate-5400.csv) · [Dual-Glass CSV](pv-dual-glass.csv) · [Framed 4-Clamp CSV](pv-framed-clamp.csv) · [Cold Snow CSV](pv-cold-snow.csv)

All three 3D PV module topologies (`pv_glass_plate_3d`, `pv_laminate_3d`, and `pv_framed_3d`) build and solve via `pv_module_build` and `pv_module_analyze` (or standalone `examples/19_pv_module_load.py`). They use quarter-symmetry `SolidMechanics`, structured `FreeQuad` + `Sweep` hexahedral layers (eliminating thin-laminate `FreeTet` aspect-ratio failures), native COMSOL `Stationary` `auxiliary_sweep` continuation with `geometricNonlinearity=True`, reaction-force static equilibrium (`IntSurface` of `solid.RFz`), layer-scoped peak principal stress (`MaxVolume` of `solid.sp1` and `solid.mises`), and optional `Eigenfrequency` modal analysis.

Recorded live runs used Windows, COMSOL 6.4.0.293, MPh 1.4.0, Python 3.14.2 and four solver cores in `client-server` mode on 2026-12-18.

![COMSOL 6.4 3D framed PV module IEC 61215 mechanical load dashboard showing mirrored full-module deflection at 5400 Pa, through-thickness peak first principal stress envelope with 4-clamp stress concentrations, bidirectional wind-snow sweep response, and layer safety factors with modal eigenfrequencies](../images/pv-framed-dashboard.png)

![COMSOL 6.4 3D bifacial dual-glass PV laminate mechanical load dashboard at 5400 Pa showing reduced deflection and neutral-axis silicon cell stress margin](../images/pv-dual-glass-dashboard.png)

## Reproduce

Use the source checkout on a workstation with COMSOL Multiphysics 6.4 and the Structural Mechanics Module licensed:

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
python examples/19_pv_module_load.py --live --mode navier_glass --output-dir outputs/pv_navier
python examples/19_pv_module_load.py --live --mode laminate_linear --output-dir outputs/pv_lam_lin
python examples/19_pv_module_load.py --live --mode laminate_5400 --output-dir outputs/pv_lam5400
python examples/19_pv_module_load.py --live --mode dual_glass --output-dir outputs/pv_dual_glass
python examples/19_pv_module_load.py --live --mode framed_clamp --output-dir outputs/pv_framed
python examples/19_pv_module_load.py --live --mode cold_snow --output-dir outputs/pv_cold_snow
```

For license-free execution over a real MCP stdio subprocess, omit `--live` and pass `--mcp-stdio`:

```bash
python examples/19_pv_module_load.py --backend mock --mode framed_clamp --mcp-stdio --output-dir outputs/mock_pv_framed
```

## Live verification results (COMSOL 6.4.0.293)

| Case | Topology & setup | Load sweep (Pa) | Peak `\|w\|` (mm) | Glass $\sigma_1$ (MPa) | Si cell $\sigma_1$ (MPa) | Frame vM (MPa) | Max $\Delta F/F$ | Eigenmodes $f_1\text{–}f_4$ (Hz) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `navier_glass` | `pv_glass_plate_3d` (1×1 m, 3.2 mm, SS, linear) | +50 | 0.9828 | 1.32 | — | — | `1.75e-7` | 15.97, 80.43, 80.43, 144.57 |
| `laminate_linear` | `pv_laminate_3d` (2×1 m, 5-layer, linear control) | +5400 | 40.36 | 164.75 | 217.29 | — | `1.09e-6` | — |
| `laminate_5400` | `pv_laminate_3d` (2×1 m, glass-backsheet, EVA, NL) | +600 → +5400 (5 pts) | 8.66 | 72.96 | 71.12 | — | `2.69e-6` | 23.00, 41.53, 80.16, 112.18 |
| `dual_glass` | `pv_laminate_3d` (2×1 m, 2+2 mm dual-glass, POE, NL) | +600 → +5400 (5 pts) | 7.80 | 66.09 | 52.40 | — | `5.01e-6` | 27.51, 47.61, 84.46, 109.01 |
| `framed_clamp` | `pv_framed_3d` (2×1 m + 30 mm Al 6063, 4-clamp, gravity, NL) | -2400 → +5400 (7 pts) | 13.21 | 104.96 | 79.51 (+5400) / **108.97 (-2400)** | 74.05 | `5.20e-7` | 25.46, 44.27, 67.15, 89.27 |
| `cold_snow` | `pv_framed_3d` (-40 °C, stiffened EVA 300 MPa, CTE, NL) | +1200 → +5400 (3 pts) | 6.89 | 174.70 | 191.83 | 234.24 | `4.58e-8` | — |

### Key physical checks & modeling scope

1. **Kirchhoff–Love analytical benchmark (`navier_glass`)**: Simply-supported 1.0 × 1.0 m × 3.2 mm tempered solar glass under 50 Pa gives `0.9828 mm` deflection vs. exact Navier series `0.9831 mm` (`0.029%` relative error) and fundamental mode `15.97 Hz` vs. analytical $f_{11} = 15.97\text{ Hz}$.
2. **Geometric nonlinearity negative control (`laminate_linear` vs. `laminate_5400`)**: Under IEC 61215 `+5400 Pa` snow load, center deflection exceeds glass thickness ($w_{\max} \gg h$). Turning off `geometricNonlinearity` overpredicts center deflection by **4.66×** (`40.36 mm` vs. `8.66 mm`) and silicon cell tensile stress by **3.05×** (`217.29 MPa` vs. `71.12 MPa`).
3. **Dual-glass neutral-axis protection (`dual_glass` vs. `laminate_5400`)**: Placing the 0.18 mm silicon cell layer on the bending neutral axis of a symmetric 2.0/POE/Si/POE/2.0 mm stack cuts silicon cell $\sigma_1$ at `+5400 Pa` from `71.12 MPa` (`SF = 1.83`) to `52.40 MPa` (`SF = 2.48`) — and nearly halves it at `+2400 Pa` (`24.64` vs. `46.22 MPa`).
4. **Wind-uplift micro-crack asymmetry (`framed_clamp`)**: On a 4-clamp glass-backsheet module, `-2400 Pa` rear wind uplift puts the silicon cell on the tension side of the neutral axis (`108.97 MPa`, `SF = 1.19`), exceeding its `+2400 Pa` front snow stress (`54.70 MPa`, `SF = 2.38`) by nearly 2×.
5. **Cold-snow CTE coupling scope (`cold_snow`)**: At `-40 °C`, EVA stiffens (`11 → 300 MPa`), cutting `+5400 Pa` deflection from `13.21 mm` to `6.89 mm`, while rigid frame-to-laminate tie modeling builds high CTE-mismatch stress (`234 MPa` frame, `175 MPa` glass). Production frame-joint designs should include a compliant `silicone_adhesive` layer (`ThinElasticLayer` or explicit gasket domain) rather than rigid tie contact. No mesh-convergence study or experimental EL crack calibration is claimed here.

### COMSOL 6.4 structural Java API traps discovered & auto-guarded

Live probing against COMSOL 6.4.0.293 revealed several structural API traps that are now normalized automatically in `guardrails/registry.py`:

1. **Feature tags**: `SolidMechanics` uses `SymmetrySolid` (not `Symmetry`), dimension-suffixed `Displacement2` / `Displacement1` / `Displacement0` (not `PrescribedDisplacement`), and `SpringFoundation2` / `SpringFoundation3` / `SpringFoundation1` (not `SpringFoundation`). `Shell` uses `FaceLoad` (not `BoundaryLoad`).
2. **Load properties**: `BoundaryLoad` / `FaceLoad` expects `forceType="ForceArea"` + `forceReferenceArea` or `forceType="FollowerPressure"` + `pressure` (raw `forceType="Pressure"`, `LoadType`, and `FperArea` fail). `Displacement2.Direction` expects `String[]` (`["0","0","1"]`).
3. **Thin-laminate meshing**: Standard `FreeTet` fails or explodes element counts on 0.18–0.45 mm layers across 2 m spans; `mesh_build(method="swept", source_faces=..., sweep_layers=...)` generates clean `FreeQuad` + `Sweep` hexahedra.
4. **Reaction force & layer extrema**: Static reaction force density on constrained boundaries is `solid.RFz` (or `reacf(w)`); `solid.Tz` is undefined in COMSOL 6.4 `SolidMechanics`. Layer-wise peak stresses use `field_integrate(operation="max", entity_dim=3, selection=...)` (`MaxVolume`).

## 中文说明

三个三维光伏组件载荷拓扑（`pv_glass_plate_3d`、`pv_laminate_3d`、`pv_framed_3d`）均可通过 `pv_module_build` + `pv_module_analyze` 两步 MCP 工具（或运行 `examples/19_pv_module_load.py`）完成建模、薄层 `FreeQuad`+`Sweep` 六面体扫掠网格划分、开启几何非线性的原生辅助扫描求解（`geometricNonlinearity=True` + 连续法）、`solid.RFz` 静力平衡校验、分层主应力/安全系数评估与可选模态分析。以上实机数据于 2026-12-18 在 Windows 平台实测采集（COMSOL 6.4.0.293、MPh 1.4.0、Python 3.14.2、四核 `client-server` 模式）。

- **Navier 钢化玻璃板解析对照 (`navier_glass`)**：1.0 × 1.0 m × 3.2 mm 简支低铁钢化玻璃在 50 Pa 均布载荷下，三维有限元中心挠度为 **`0.9828 mm`**，与 Kirchhoff–Love Navier 级数解析解（`0.9831 mm`）相对误差仅 **`0.029%`**；一阶模态 **`15.97 Hz`** 与理论基频吻合；支反力平衡误差 **`1.75e-7`**。
- **几何非线性膜硬化负对照 (`laminate_linear` vs `laminate_5400`)**：2.0 × 1.0 m 五层玻璃/EVA/电池片/EVA/背板组件在 IEC 61215 `+5400 Pa` 雪载下中心挠度远超玻璃厚度。关闭几何非线性会高估中心挠度 **4.66 倍**（`40.36 mm` vs `8.66 mm`）并高估电池片主应力 **3.05 倍**（`217.29 MPa` vs `71.12 MPa`）；开启几何非线性辅助扫描后全 5 档静力平衡误差 $\le 2.69 \times 10^{-6}$，一阶基频 **`23.00 Hz`**。
- **双玻 POE 组件中性轴减应力效应 (`dual_glass`)**：对称 2.0 mm 双面钢化玻璃 + POE 将 0.18 mm 硅片置于弯曲中性轴附近，`+5400 Pa` 电池片峰值第一主应力由单玻的 `71.12 MPa` 降至 **`52.40 MPa`**（安全系数由 `1.83` 提升至 **`2.48`**；`+2400 Pa` 下由 `46.22 MPa` 降至 `24.64 MPa`），最大挠度降至 **`7.80 mm`**，基频升至 **`27.51 Hz`**。
- **带 6063 铝边框 4 点夹具双向风雪载荷 (`framed_clamp`)**：完整包含 30 mm 铝边框、4 点安装夹具与自重，单次辅助扫描覆盖 `-2400 → +5400 Pa` 7 个工况，全档支反力平衡误差 $\le 5.20 \times 10^{-7}$。清晰复现单玻背板组件的**负压风揭隐裂不对称效应**：`-2400 Pa` 背面风载使电池片处于受拉侧，第一主应力高达 **`108.97 MPa`**（`SF = 1.19`），显著高于 `+2400 Pa` 正面雪载（`54.70 MPa`，`SF = 2.38`）；`+5400 Pa` 重雪载下最大挠度 **`13.21 mm`**（`L/76`），夹具区玻璃峰值应力达 **`104.96 MPa`**（提示重雪区需加厚边框或增设中间横梁），前四阶模态 **`25.46 / 44.27 / 67.15 / 89.27 Hz`**。
- **-40 °C 低温雪载热-力耦合 (`cold_snow`)**：低温下 EVA 弹性模量由 `11 MPa` 硬化至 `300 MPa`，`+5400 Pa` 挠度降至 `6.89 mm`；同时因本模型边框与层压件为刚性绑定，铝/玻璃/硅热膨胀系数失配产生显著热应力（边框 `234 MPa`、玻璃 `175 MPa`），工程细化分析中应引入柔性 `silicone_adhesive` 密封胶层或 `ThinElasticLayer`。本次验证聚焦流程与力学守恒，未开展网格收敛与 EL 隐裂实验标定。
