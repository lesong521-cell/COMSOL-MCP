# Lithium crystallization, plating, dendrite growth & Sand's time (`SecondaryCurrentDistribution` / `TertiaryCurrentDistributionNernstPlanck` + Deformed Geometry)

[中文说明](#中文说明) · [DC Dendrite CSV](li-dendrite-dc-2d.csv) · [Pulse-Reverse CSV](li-dendrite-pulse-2d.csv) · [Tertiary 2D CSV](li-dendrite-tertiary-2d.csv) · [1D Sand's Time CSV](li-plating-1d-onset.csv)

All three lithium plating topologies (`li_dendrite_growth_2d` in `dc` or `pulse_reverse` mode plus static negative control, `li_dendrite_tertiary_2d`, and `li_plating_1d_onset`) build and solve via `lithium_plating_build` and `lithium_plating_analyze` (or standalone `examples/22_lithium_plating.py`). They automatically configure `comp.defineAllFrames(True)`, 2-argument Deformed Geometry nodes (`DeformingDomainDeformedGeometry`, `PrescribedNormalMeshDisplacementDeformedGeometry`, `PrescribedNormalMeshVelocityDeformedGeometry`), exact bounding-box boundary classification on curved Gaussian seed electrodes, depositing `Species`/`Ms`/`rhos` arrays, and real-machine COMSOL 6.4 native PNG export (`format="native_png"`).

Recorded live runs used Windows, COMSOL 6.4.0.293, MPh 1.4.0, Python 3.14.2, and four solver cores in `client-server` mode on 2026-12-23. Every image below is an **unmodified native COMSOL 6.4.0.293 render** exported through `PlotGroup` + `Image` (`format="native_png"`), not a matplotlib reconstruction.

<p align="center">
  <a href="../images/li-dendrite-dc-2d-native.png"><img src="../images/li-dendrite-dc-2d-native.png" width="49%" alt="COMSOL 6.4 native 2D DC lithium dendrite growth with deformed mesh and current streamlines at 1200 s"></a>
  <a href="../images/li-dendrite-pulse-2d-native.png"><img src="../images/li-dendrite-pulse-2d-native.png" width="49%" alt="COMSOL 6.4 native 2D pulse-reverse suppressed lithium deposition with deformed mesh and current streamlines at 1200 s"></a>
</p>

<p align="center">
  <a href="../images/li-dendrite-tertiary-conc-native.png"><img src="../images/li-dendrite-tertiary-conc-native.png" width="49%" alt="COMSOL 6.4 native 2D binary LiPF6 Nernst-Planck Li+ concentration polarization and deformed dendrite tip at 600 s"></a>
  <a href="../images/li-plating-1d-onset-native.png"><img src="../images/li-plating-1d-onset-native.png" width="49%" alt="COMSOL 6.4 native 1D Li+ concentration depletion curves from t=0 to t=40 s at 80 A/m^2"></a>
</p>

Official COMSOL 6.4 `pulse_reverse_plating.mph` tutorial solved from a temporary copy (`std1`, `dset1`, `pg5`):

![COMSOL 6.4 native render of official pulse_reverse_plating.mph tutorial](../images/li-official-pulse-reverse-native.png)

## Reproduce

```bash
python examples/22_lithium_plating.py --live --mode all --output-dir outputs/li_live
python examples/22_lithium_plating.py --backend mock --mode all
python examples/22_lithium_plating.py --backend mock --mode dendrite_dc --mcp-stdio
```

## Live verification results (COMSOL 6.4.0.293)

| Mode | Physics & Mode | Duration | Key Measured Result | Reference / Check | Status |
| --- | --- | ---: | --- | --- | --- |
| `dendrite_dc` | 2D `cd` + Deformed Geometry (DC, `40 A/m²`) | `1200 s` | `y_tip`: `4.000 → 10.299 µm` (`+6.299 µm`); `y_flat`: `0.000 → 6.150 µm` (`+6.150 µm`); protrusion amp **`+0.149 µm`** (`+3.7%`) | Faraday `6.466 µm` (`3.74%` rel err) | PASS |
| `dendrite_pulse_reverse` | 2D dual `cd`+`cd2` (`90%` fwd, `i_rev = -400 A/m²`) | `1200 s` | `y_tip`: `4.000 → 9.933 µm` (`+5.933 µm`); `y_flat`: `0.000 → 6.244 µm` (`+6.244 µm`); protrusion amp **`-0.311 µm`** (`-7.8%`) | Leveling check `Δamp < 0` (`5.84%` vs Faraday mean) | PASS |
| `dendrite_static_control` | 2D `cd` (`include_deformed_geometry=False`) | `1200 s` | `dy_tip = 0.000 µm`, `dy_flat = 0.000 µm` | Negative control verified | PASS |
| `dendrite_tertiary` | 2D `tcd` (binary LiPF₆) + Deformed Geometry (`40 A/m²`) | `600 s` | `c_Li+` cathode min `999.05 → 872.63 mol/m³` (**`12.74%`** depletion), domain avg `937.29 mol/m³`, `dy_tip = +4.219 µm`, `dy_flat = +3.048 µm` | Bounded analytical `861.81 mol/m³` | PASS |
| `plating_1d_onset` | 1D `tcd` (`L = 100 µm`, `80 A/m²`) | `40 s` | `c_Li+(0)`: `999.83 → 621.27 mol/m³` | Sand's analytic `614.19 mol/m³` (**`1.15%`** max rel err, `τ_S = 268.73 s`) | PASS |
| `official_pulse_reverse` | Official `pulse_reverse_plating.mph` (`std1`, `pg5`) | `1 h` | Native export succeeded (`dset1`) | Visual audit passed | PASS |

## COMSOL 6.4 lithium plating API traps discovered & guarded

1. **`ElectrodepositionSecondary` / `ElectrodepositionTertiaryNP` feature tags**: Reject `ElectrodeSurface` and `DeformingElectrodeSurface`; require **`DepositingElectrodeSurface`** and **`DepositingElectrodeReaction`**.
2. **`Box` selection default `condition="intersects"`**: On a 41-point Gaussian cathode polygon, default `intersects` grabs adjacent vertical wall segments and leaves only 38 of 40 cathode edges assigned, triggering mesh shear inversion (`t = 317 s`). `lithium_plating.py` classifies boundaries directly from `boundary_inspect` bounding boxes (`40/40` edges assigned cleanly).
3. **2-argument Deformed Geometry nodes**: `DeformingDomainDeformedGeometry`, `PrescribedNormalMeshDisplacementDeformedGeometry`, and `PrescribedNormalMeshVelocityDeformedGeometry` require `comp.defineAllFrames(True)` before calling 2-argument `comp.common().create(tag, javaType)`.
4. **`TertiaryCurrentDistributionNernstPlanck` silent `i0` trap**: `ElectrodeReaction` defaults to `i0Type="MassActionLaw"` (reading `i0_ref = 5e-3 A/m²`, silently ignoring `i0`). Always set `i0Type="userdef"` when passing `i0`.
5. **1D `LineGraph` blank-axis trap**: A dynamically created `LineGraph` under `PlotGroup1D` starts with an empty selection `[]` and renders blank `[-1, 1]` axes unless `lg.selection().all()` is called. Fixed in `native_plot.py`.

## Native PNG SHA-256 digests

- `docs/images/li-dendrite-dc-2d-native.png`: `8501e25cf15bf42d2e8a2e5863d08857d980ec540a73cf68f80a72cf470bf380`
- `docs/images/li-dendrite-pulse-2d-native.png`: `dfe97aece660c17e65fb12c31f3363d73c34eb4a0ba98abddd424601eacb7bf8`
- `docs/images/li-dendrite-tertiary-conc-native.png`: `dac4203015165c16da1252fb7aeb9847f43d2597834f42747badfd97f254b148`
- `docs/images/li-plating-1d-onset-native.png`: `4953c81895b8ad2656506a03f33325b1b5c182cbdb9a20939898f94a073e1f91`

---

## 中文说明

上述全部 5 个工况均通过 `lithium_plating_build` + `lithium_plating_analyze`（以及独立示例 [`examples/22_lithium_plating.py`](../../examples/22_lithium_plating.py)）在 Windows COMSOL 6.4.0.293 真机 `client-server` 模式下实测完成。全部配图均通过 `result_export(format="native_png")` 由 COMSOL 原生 `PlotGroup` + `Image` 导出，**非 matplotlib 重绘**，并逐图经过人工视觉审核：

- **2D 直流锂枝晶生长（`dendrite_dc`）**：`40 A/m²` 恒流电镀 `1200 s`，尖端从 `4.000` 长到 `10.299 µm`（`+6.299 µm`），平底从 `0.000` 长到 `6.150 µm`（`+6.150 µm`），凸起幅值净增 **`+0.149 µm`（`+3.7%`）**，平均厚度与法拉第理论 `6.466 µm` 偏差 `3.74%`。
- **2D 脉冲反镀抑制枝晶（`dendrite_pulse_reverse`）**：参考官方 `pulse_reverse_plating.mph` 的双二次电流分布架构（`cd` 正向占空比 `90%` + `cd2` 反向 `-400 A/m²`），`1200 s` 后凸起幅值从 `4.000` 降至 `3.689 µm`（净变化 **`-0.311 µm`，`-7.8%` 整平**）。
- **2D 静态负对照（`dendrite_static_control`）**：关闭变形几何后 `dy_tip = dy_flat = 0.000 µm`，验证网格变形驱动链路真实有效。
- **2D 三次电流分布 Nernst-Planck 锂枝晶（`dendrite_tertiary`）**：二元 LiPF₆ 电解质 `600 s` 求解，阴极最低 Li⁺ 浓度从 `999.05` 降至 **`872.63 mol/m³`（耗竭 `12.74%`，有界解析解 `861.81 mol/m³`）**，尖端生长 `+4.219 µm`（原生原图可见明显尖锐枝晶头与浓差梯度）。
- **1D 锂析出/Sand 时间验证（`plating_1d_onset`）**：`L = 100 µm`、`80 A/m²`、`0..40 s`，阴极表面 Li⁺ 从 `999.83` 降至 **`621.27 mol/m³`**，与 Sand 解析解 `614.19 mol/m³` 最大相对误差仅 **`1.15%`**（`τ_S = 268.73 s`）。
