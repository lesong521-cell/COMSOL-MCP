# Electromagnetics simulation (`InductionCurrents`, `ElectromagneticWaves` & `ElectromagneticHeating`)

[中文说明](#中文说明) · [Parallel Wires CSV](em-parallel-wires-2d.csv) · [Induction Heating CSV](em-induction-heating-2daxi.csv) · [RF Cavity CSV](em-cavity-resonator-3d.csv)

All three electromagnetics topologies (`em_parallel_wires_2d`, `em_induction_heating_2daxi` including the omitted-`AmperesLawSolid` negative control, and `em_cavity_resonator_3d`) build and solve via `electromagnetics_build` and `electromagnetics_analyze` (or standalone `examples/21_electromagnetics.py`). They automatically guard COMSOL 6.4's `InductionCurrents` interface tag, `relpermittivity`/`relpermeability` property mirroring, explicit `2*pi*r` axisymmetric integration, `HeatFluxBoundary(HeatFluxType='ConvectiveHeatFlux')`, `entity_dim=2` RF impedance wall materials, and real-machine COMSOL 6.4 native PNG export (`format="native_png"`).

Recorded live runs used Windows, COMSOL 6.4.0.293, MPh 1.4.0, Python 3.14.2, and four solver cores in `client-server` mode on 2026-12-23. Every image below is an **unmodified native COMSOL 6.4.0.293 render** exported through `PlotGroup` + `Image` (`format="native_png"`), including 270° `Revolve2D` 3D cutaway plots for the 2D axisymmetric induction heater.

<p align="center">
  <a href="../images/em-parallel-wires-2d-native.png"><img src="../images/em-parallel-wires-2d-native.png" width="49%" alt="COMSOL 6.4 native 2D parallel wires |B| and Az contours at 100 A"></a>
  <a href="../images/em-cavity-resonator-3d-native.png"><img src="../images/em-cavity-resonator-3d-native.png" width="49%" alt="COMSOL 6.4 native 3D WR-90 RF cavity TE101 |E| mode at 9.2727 GHz"></a>
</p>

<p align="center">
  <a href="../images/em-induction-heating-3d-native.png"><img src="../images/em-induction-heating-3d-native.png" width="49%" alt="COMSOL 6.4 native 3D Revolve2D cutaway billet temperature in 10 kHz induction heating"></a>
  <a href="../images/em-induction-bfield-3d-native.png"><img src="../images/em-induction-bfield-3d-native.png" width="49%" alt="COMSOL 6.4 native 3D Revolve2D cutaway billet and coil |B| in 10 kHz induction heating"></a>
</p>

Official COMSOL 6.4 `helmholtz_coil.mph` tutorial solved from a temporary copy (`std1`, `dset1`, `pg1`):

![COMSOL 6.4 native 3D Helmholtz coil |B| render from official tutorial](../images/em-helmholtz-coil-3d-native.png)

## Reproduce

```bash
python examples/21_electromagnetics.py --live --mode all --output-dir outputs/em_live
python examples/21_electromagnetics.py --backend mock --mode all
python examples/21_electromagnetics.py --backend mock --mode parallel_wires_2d --mcp-stdio
```

## Live verification results (COMSOL 6.4.0.293)

| Mode | Physics & Study | Key Measured Result | Analytical / Check | Status |
| --- | --- | --- | --- | --- |
| `parallel_wires_2d` | 2D `mf` (`Stationary` aux sweep `25/50/100 A`) | `F_x(100 A) = +6.6478 / -6.6506 mN/m`; `B_peak = 0.4582 mT` | Exact Ampere `6.6667 mN/m` (**`0.283%`** rel err); Newton 3rd law **`0.042%`** | PASS |
| `induction_heating_2daxi` | 2D axi `mf`+`ht`+`emh1` (`FrequencyStationary`, `10 kHz`, `800 A`) | `Q_em = 17.043924 W`, `Q_conv = 17.043924 W`, `T_max = 341.68 K` (`ΔT = +48.53 K`), `B_max = 0.07038 T` | First-law `2*pi*r` balance **`6.06e-12`** rel err (`δ = 0.661 mm`) | PASS |
| `induction_no_amperes_law` | 2D axi omitting `AmperesLawSolid` (negative control) | `Q_em = 2.37e-31 W`, `T_max = 293.15 K` (`ΔT = 0 K`) | Silent `FreeSpace` trap detected cleanly | PASS |
| `cavity_resonator_3d` | 3D WR-90 `emw` + lossy Cu `Impedance` (`Eigenfrequency`) | **`f = 9.272657 GHz`**, **`Q = 7769.73`** | Exact TE₁₀₁ `9.273197 GHz` (**`0.0058%`** err), `Q = 7769.97` (**`0.0030%`** err) | PASS |
| `official_helmholtz` | Official `helmholtz_coil.mph` (`std1`, `dset1`, `pg1`) | Native 3D `|B|` render exported (`err=[]`) | Visual audit passed | PASS |

## Induction verification semantics

The nominal check requires positive deposited power and an absolute imbalance
below 1% of that power, rather than accepting an arbitrary tiny denominator.
This is a stationary energy-closure check, not a calibrated bound on the expected
heating magnitude. For the omitted-feature negative control, the deposited
power, outgoing power, and absolute imbalance must each have magnitude below
1 µW; maximum temperature must differ from ambient by less than 1 mK. These
are numerical acceptance tolerances for the modeled no-source control, not
experimental instrument accuracy. The legacy `silent_freespace_trap_detected`
flag only identifies near-zero deposited power with the feature omitted; it
does not by itself guarantee `passed`.

New analysis responses and generated summary CSVs include
`energy_balance_abs_error_W`. For |Q_em| ≤ 1e-9 W the relative error is undefined
for reporting purposes (`null` in JSON, empty CSV field), not zero. Archived
live results above and their original CSV are unchanged; the stricter control
check has not been rerun with licensed COMSOL.

## COMSOL 6.4 electromagnetics API traps discovered & guarded

1. **`MagneticFields` fails**: COMSOL 6.4 uses `InductionCurrents` (`mf`), `MagnetostaticsNoCurrents` (`mfnc`), and RF `ElectromagneticWaves` (`emw`).
2. **Short permittivity/permeability keys**: `InductionCurrents.Coil` and `ElectromagneticWaves` read `relpermittivity`/`relpermeability` in `propertyGroup("def")`, throwing `未定义“域线圈 1”所需的材料属性“epsilonr”` when only `relativepermittivity` is set. `material_property_groups()` now mirrors both keys automatically.
3. **Silent `FreeSpace` trap**: Omitting `AmperesLawSolid` silently leaves conducting billets as free space (`2.37e-31 W`, `ΔT = 0 K` vs `17.04 W`, `+48.53 K`).
4. **2D axisymmetric `2*pi*r` factor**: `IntSurface("mf.Qrh")` and `IntLine("ht.ntflux")` do **not** auto-multiply by `2*pi*r`; integrate `2*pi*r*...` explicitly.
5. **`HeatTransfer` convection tag**: Direct `ConvectiveHeatFlux` fails in COMSOL 6.4; use `HeatFluxBoundary` with `HeatFluxType="ConvectiveHeatFlux"`, `h`, `Text`.
6. **3D RF `Impedance` & `Eigenfrequency` mesh**: Assign copper wall material with `entity_dim=2` (`surfaceImpedanceDefinition="fromMaterial"`), and use explicit `FreeTet` + `hmax` (physics-controlled `autoMeshSize` fails on `emw`).
7. **`Revolve2D` dataset tag**: Dataset type is `Revolve2D` (not `Revolution2D`), and tags must **not** start with `_` (otherwise COMSOL rejects auto-generated `spacevars`).

## Native PNG SHA-256 digests

- `docs/images/em-parallel-wires-2d-native.png`: `36d9f3a259c254ed88f716f3d4ff233acd5716561a08555614c6565626266595`
- `docs/images/em-induction-heating-3d-native.png`: `c2308c2babc554247ab07c8252a6d07d67b75c318fbe5e5e53440b6e3c6f65eb`
- `docs/images/em-induction-bfield-3d-native.png`: `0f9d6df52aba5ec34032faab2b466fa9fff028d1c7a7eb2b229983afc0c24f9f`
- `docs/images/em-cavity-resonator-3d-native.png`: `8699cce16e7de38401cb7fc6998f0b69cb37fba0adbfd18a3564796efe849ddf`
- `docs/images/em-helmholtz-coil-3d-native.png`: `f116ad8bf99cced0e3ffabf2d32c7ffd4ec750854a4704817977d2cf159282f0`

---

## 中文说明

上述电磁仿真拓扑均通过 `electromagnetics_build` + `electromagnetics_analyze`（以及独立示例 [`examples/21_electromagnetics.py`](../../examples/21_electromagnetics.py)）在 Windows COMSOL 6.4.0.293 真机 `client-server` 模式下实测通过。全部配图均通过 `result_export(format="native_png")` 由 COMSOL 原生导出（2D 轴对称感应加热采用 `Revolve2D` 270° 剖视三维渲染），**非 matplotlib 重绘**，并逐图完成视觉审核：

- **2D 平行载流导线（`parallel_wires_2d`）**：`25/50/100 A` 辅助扫描，`100 A` 下洛伦兹力 `+6.6478 / -6.6506 mN/m`，与安培解析解 `6.6667 mN/m` 相对误差仅 **`0.283%`**，牛顿第三定律平衡误差 **`0.042%`**。
- **2D 轴对称感应加热（`induction_heating_2daxi`）**：`10 kHz`、`800 A` `FrequencyStationary` 稳态耦合求解，`Q_em = Q_conv = 17.043924 W`（显式 `2*pi*r` 积分），能量守恒相对误差 **`6.06e-12`**，最高温度 `341.68 K`（`ΔT = +48.53 K`），峰值磁密 `0.07038 T`；漏加 `AmperesLawSolid` 负对照得到 `2.37e-31 W`（`ΔT = 0 K`），清晰复现默认 `FreeSpace` 静默陷阱。
- **3D WR-90 矩形射频谐振腔（`cavity_resonator_3d`）**：铜壁 `Impedance`（`entity_dim=2`）本征频率 **`f = 9.272657 GHz`**（误差 **`0.0058%`**），品质因数 **`Q = 7769.73`**（误差 **`0.0030%`**）。
- **官方亥姆霍兹线圈（`official_helmholtz`）**：基于临时副本求解 `helmholtz_coil.mph` 并原生导出 `|B|` 三维渲染图。
