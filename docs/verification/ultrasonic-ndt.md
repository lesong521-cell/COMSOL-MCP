# Ultrasonic NDT simulation (`ElasticWavesTimeExplicit`, `PressureAcousticsTimeExplicit`, `PiezoelectricEffectTimeExplicit` & Lamb `ModeAnalysis`)

[中文说明](#中文说明) · [Pulse-Echo Defect CSV](ut-pulse-echo-defect.csv) · [Baseline CSV](ut-pulse-echo-baseline.csv) · [PZT-5H CSV](ut-pulse-echo-pzt5h.csv) · [Angle-Beam CSV](ut-angle-beam-45deg.csv) · [Immersion CSV](ut-immersion-water-al.csv) · [Lamb Dispersion CSV](ut-lamb-dispersion-2d.csv)

All four ultrasonic NDT topologies (`ut_pulse_echo_2d` with traction or coupled PZT-5H wafer, `ut_angle_beam_2d`, `ut_immersion_2d` including the uncoupled negative control, and `ut_lamb_dispersion_2d`) build and solve via `ultrasonic_ndt_build` and `ultrasonic_ndt_analyze` (or standalone [`examples/23_ultrasonic_ndt.py`](../../examples/23_ultrasonic_ndt.py)). They automatically guard COMSOL 6.4's explicit dG-FEM tags (`ElasticWavesTimeExplicit`, `PressureAcousticsTimeExplicit`, `TransientPressureAcoustics`), `BoundaryLoad` / `PrescribedVelocity` 3-component vectors in 2D, `AcousticStructureBoundaryTimeExplicit` empty-selection trap, `VectorBase` `outofplane="1"` orientation with column-major `StressCharge.eES`, scalar-only `def.relativepermittivity`, `SymmetrySolid` infinite-plate Lamb cross-section BCs, and real-machine COMSOL 6.4 native PNG export (`format="native_png"`).

Recorded live runs used Windows, COMSOL 6.4.0.293, MPh 1.4.0, Python 3.14.2, and four solver cores in `client-server` mode on 2027-01-01. Every image below is an **unmodified native COMSOL 6.4.0.293 render** exported through `PlotGroup` + `Image` (`format="native_png"`).

<p align="center">
  <a href="../images/ut-pulse-echo-defect-native.png"><img src="../images/ut-pulse-echo-defect-native.png" width="49%" alt="COMSOL 6.4 native 2D pulse-echo velocity field scattering off a 10 mm horizontal crack at 15 mm depth"></a>
  <a href="../images/ut-pulse-echo-pzt5h-native.png"><img src="../images/ut-pulse-echo-pzt5h-native.png" width="49%" alt="COMSOL 6.4 native 2D coupled PZT-5H piezoelectric transducer radiating 500 kHz waves into aluminum"></a>
</p>

<p align="center">
  <a href="../images/ut-angle-beam-45deg-native.png"><img src="../images/ut-angle-beam-45deg-native.png" width="49%" alt="COMSOL 6.4 native 2D angle-beam 28 deg PMMA wedge refracting a 44.8 deg shear wave onto a vertical bottom crack"></a>
  <a href="../images/ut-lamb-mode-native.png"><img src="../images/ut-lamb-mode-native.png" width="49%" alt="COMSOL 6.4 native 2D Lamb wave A0 mode displacement profile at 400 kHz in a 4 mm steel plate"></a>
</p>

<p align="center">
  <a href="../images/ut-immersion-water-p-native.png"><img src="../images/ut-immersion-water-p-native.png" width="49%" alt="COMSOL 6.4 native 2D immersion testing acoustic pressure wave packet in water"></a>
  <a href="../images/ut-immersion-solid-vel-native.png"><img src="../images/ut-immersion-solid-vel-native.png" width="49%" alt="COMSOL 6.4 native 2D immersion testing transmitted elastic wave velocity in aluminum"></a>
</p>

Official COMSOL 6.4 `piezoacoustic_transducer.mph` tutorial (`acpr` + `solid` + `es` + `asb1` + `pze1`) solved fresh from a temporary copy (`std1`, `dset1`, `pg3`):

![COMSOL 6.4 native 3D cutaway acoustic pressure render from official piezoacoustic_transducer.mph tutorial](../images/ut-official-piezoacoustic-3d-native.png)

## Reproduce

```bash
python examples/23_ultrasonic_ndt.py --live --mode all --output-dir outputs/ut_live
python examples/23_ultrasonic_ndt.py --backend mock --mode all
python examples/23_ultrasonic_ndt.py --backend mock --mode pulse_echo_defect --mcp-stdio
```

## Live verification results (COMSOL 6.4.0.293)

| Mode | Physics & Study | Key Measured Result | Analytical / Check | Status |
| --- | --- | --- | --- | --- |
| `pulse_echo_defect` | 2D `elte` (`Transient`, 500 kHz, 10 mm `Fracture` at 15 mm) | `cp = 5849.94 m/s`, `cs = 3181.50 m/s`, echo `8.37 µs` (`2.101e-2 m/s`) | `cp`/`cs` err **`8.39e-7` / `7.41e-7`**; expected `8.13 µs`; depth **`15.71 mm`** vs `15.00 mm` | PASS |
| `pulse_echo_baseline` | 2D `elte` (`Transient`, 500 kHz, defect-free steel) | Backwall echo `13.60 µs` (`1.622e-2 m/s`); differential `|Δv| = 2.089e-2 m/s` at `8.37 µs` | Expected `13.26 µs`; baseline depth **`31.00 mm`** vs `30.00 mm`; diff depth **`15.71 mm`** | PASS |
| `pulse_echo_pzt5h` | 2D `elte`+`es`+`pzete1`+`VectorBase` (PZT-5H on Al, 100 V, 500 kHz) | `cp = 6197.824 m/s`, `cs = 3121.953 m/s`, `max |v| = 0.0853 m/s`, bottom peak `7.06 µs` | `cp`/`cs` err **`5.87e-16` / `1.46e-16`**; one-way arrival `7.03 µs` | PASS |
| `angle_beam_45deg` | 2D `elte` (28° PMMA wedge on Al, 400 kHz, 6 mm vertical crack) | Refracted ray `0.1388 m/s` vs normal `0.0515 m/s` (**`2.69×`**); crack tip `0.2940 m/s` | Snell pure shear **`44.80°`** (`θ_c1 = 19.61°`, `θ_c2 = 41.78°`); peak crack frame `40` | PASS |
| `immersion_water_al` | 2D `pate`+`elte`+`asbte1` (`.selection().all()`, 400 kHz) | Water peak `13,632 Pa`; transmitted Al `|v| = 7.231e-4 m/s` | `Z_water = 1.477 MRayl`, `Z_Al = 16.734 MRayl`, `R = 0.8378` | PASS |
| `immersion_uncoupled_control` | 2D `pate`+`elte` omitting `asbte1` (negative control) | Water peak `12,779 Pa`; solid `|v| = 0.0 m/s` | Zero fluid-solid transmission confirmed | PASS |
| `lamb_dispersion_2d` | 2D `solid`+`SymmetrySolid` (`ModeAnalysis`, 4 mm steel, 100–400 kHz) | `100/200/300/400 kHz` A0/S0 phase speeds match exact Rayleigh-Lamb | Max rel err: **A0 `4.16e-5` (0.0042%)**, **S0 `1.52e-6` (0.00015%)** | PASS |
| `official_piezoacoustic` | Official `piezoacoustic_transducer.mph` (`std1`, `dset1`, `pg3`) | Solved fresh (`~9 s`), native 3D cutaway pressure exported (`err=[]`) | Visual audit passed (60 kHz) | PASS |

### Lamb dispersion detail (`lamb_dispersion_2d`, 4 mm carbon steel)

| Frequency (kHz) | `fd` (MHz·mm) | A0 Analytical (m/s) | A0 COMSOL (m/s) | A0 Rel Err | S0 Analytical (m/s) | S0 COMSOL (m/s) | S0 Rel Err |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 0.4 | 1728.58 | 1728.59 | `4.76e-6` | 5331.30 | 5331.30 | `7.80e-7` |
| 200 | 0.8 | 2191.79 | 2191.82 | `1.25e-5` | 5303.60 | 5303.59 | `7.30e-7` |
| 300 | 1.2 | 2442.82 | 2442.88 | `2.42e-5` | 5247.00 | 5247.00 | `3.77e-7` |
| 400 | 1.6 | 2596.36 | 2596.47 | `4.16e-5` | 5134.08 | 5134.08 | `1.52e-6` |

## Official COMSOL 6.4 tutorials inspected

- `Acoustics_Module/Ultrasound/angle_beam_ndt.mph` (`elte` + `es` + `cir`, `PiezoelectricEffectTimeExplicit`, `VectorBase`, `AbsorbingLayer`, `mat3` PZT-5H `StressCharge`/`StrainCharge`, `Fracture`, `LowReflectingBoundary`)
- `Acoustics_Module/Ultrasound/lamb_waves_ndt_plate.mph` (2D `solid` `ModeAnalysis` `std1` + 3D `elte` `Transient` `std2` — note `std1` ships with a 250-step sweep while `std2` is multi-hour 3D)
- `Acoustics_Module/Ultrasound/flow_meter_piezoelectric_transducers.mph` (`ConvectedWaveEquation` + `ElasticWavesTimeExplicit` + `Electrostatics` + `AcousticStructureBoundaryTimeExplicit` + `PiezoelectricEffectTimeExplicit`)
- `Acoustics_Module/Piezoelectric_Devices/piezoacoustic_transducer.mph` (`acpr` + `solid` + `es` + `asb1` + `pze1`; solved fresh in `~9 s`)
- `Acoustics_Module/Elastic_Waves/scattered_field_elastic_waves.mph`, `Building_and_Room_Acoustics/porous_absorber_time_domain.mph`, `Tutorials,_Pressure_Acoustics/gaussian_explosion.mph`

## COMSOL 6.4 ultrasonic API traps discovered & guarded

1. **Real transient/explicit tags**: `PressureAcousticsTransient` throws an unknown interface error; use `TransientPressureAcoustics` (`actd`). Time-explicit dG-FEM tags are `ElasticWavesTimeExplicit` (`elte`), `PressureAcousticsTimeExplicit` (`pate`), and `ConvectedWaveEquation` (`cwe`). Frequency elastic tag is `ElasticWaves` (`elw`).
2. **2D 3-component vectors & `elte` feature names**: `elte` uses `PrescribedVelocity` (not `Velocity`), `Symmetry` (not `SymmetrySolid`), `Fracture`, `LowReflectingBoundary`, `PiezoelectricMaterialModel`, and sub-feature `eltem1/Damping` (not top-level `elte.Damping`). `BoundaryLoad.forceReferenceArea` and `PrescribedVelocity.v` **require length-3 vectors even in 2D**, and `Fracture.kPerArea` expects a 9-element array.
3. **Evaluable wave variables**: Evaluate `elte.vel`, `elte.p`, `elte.I2s`, `elte.cp`, `elte.cs`, `vx`, `vy`, and `p` (for `pate`) — not `elte.vx`/`elte.disp`/`pate.p`/`pate.vel`.
4. **Empty `AcousticStructureBoundaryTimeExplicit` selection**: It initializes with `[]` in COMSOL 6.4; calling `mp.selection().all()` populates the fluid-solid interface cleanly.
5. **2D plane-strain PZT-5H orientation**: Requires `comp.coordSystem().create(tag, geom_tag, 'VectorBase')` (not `BaseVectorSystem`) with `outofplane="1"`, `base=[["1","0","0"],["0","0","1"],["0","1","0"]]`, and **column-major** `StressCharge.eES` (18 entries); omitting `outofplane="1"` silently yields `elte.vel = 0 m/s`.
6. **Scalar-only `def.relativepermittivity`**: COMSOL 6.4 throws `期望为标量值` when a 3- or 9-element permittivity array is mirrored to `def.relativepermittivity`. `material_property_groups()` now mirrors `relativepermittivity`/`relpermittivity` only for scalar values; anisotropic PZT-5H uses `def.relpermittivity` (`["1704.4","1704.4","1433.6"]`) and `StressCharge.epsilonrS`.
7. **Absorbing layers & infinite-plate Lamb BCs**: Coordinate-system absorbing layers use `AbsorbingLayer` or `PML` (not `PerfectlyMatchedLayer`). 2D `ModeAnalysis` Lamb dispersion strips need `SymmetrySolid` (`u_x = 0`) on left/right edges to suppress lateral bar width modes (reducing S0 error from `9.61%` to **`0.00015%`**).

## Native PNG SHA-256 digests

- `docs/images/ut-pulse-echo-defect-native.png`: `35dc15d6b0c33f16d80d327bde3f4e0dc36f774ee8bddfba171471ae0db22ca0`
- `docs/images/ut-pulse-echo-pzt5h-native.png`: `42402a7d76e761840ba10729c920304181e15abd179b9945660cf1afac510ff1`
- `docs/images/ut-angle-beam-45deg-native.png`: `d26736ce0b91e73c5d0c49fc3cb12eaa94e96893a2dfa6d12345c0ad227e7a56`
- `docs/images/ut-immersion-water-p-native.png`: `891aa23bbee5e83be967775eee43842e8b12b1515641f568971d73b6209309f6`
- `docs/images/ut-immersion-solid-vel-native.png`: `b5a3bde939903a13bd4a90a46aee6143d64768e8b19fdfba280494750abaa9ca`
- `docs/images/ut-lamb-mode-native.png`: `b279d5b0bf235fd8eb355e5c90a853f120395c22b3187f6ea2ffd3f4736be2bd`
- `docs/images/ut-official-piezoacoustic-3d-native.png`: `d1fe7d45248bdf86e937181b84b9bf8025b2a84a14b19d9c362fc316f4026f26`

---

## 中文说明

全部四类超声无损检测拓扑（含应力脉冲/PZT-5H 压电晶片的 `ut_pulse_echo_2d`、斜探头横波折射 `ut_angle_beam_2d`、水浸耦合与无耦合负对照 `ut_immersion_2d`、以及 Lamb 波色散 `ut_lamb_dispersion_2d`）均通过 `ultrasonic_ndt_build` + `ultrasonic_ndt_analyze`（及独立脚本 [`examples/23_ultrasonic_ndt.py`](../../examples/23_ultrasonic_ndt.py)）在 Windows COMSOL 6.4.0.293 真机 `client-server` 模式下实测通过。全部配图均通过 `result_export(format="native_png")` 由 COMSOL 原生导出并逐图完成视觉审核：

- **2D 脉冲回波探伤（`pulse_echo_defect` / `pulse_echo_baseline`）**：`500 kHz` 碳钢板（`10 mm` 水平零厚度 `Fracture` 裂纹位于 `15 mm` 深度），`cp = 5849.94 m/s`（误差 **`8.39e-7`**）、`cs = 3181.50 m/s`（误差 **`7.41e-7`**）；缺陷回波与差分 A 扫 `|Δv|` 峰值均位于 **`8.37 µs`**（解析预期 `8.13 µs`），反演深度 **`15.71 mm`**（真实 `15.00 mm`）；无缺陷基线底波 `13.60 µs`（反演厚度 **`31.00 mm`** vs `30.00 mm`）。
- **2D PZT-5H 压电超声换能器（`pulse_echo_pzt5h`）**：采用 `VectorBase`（`outofplane="1"`）+ 列主序 `StressCharge.eES` + `PiezoelectricEffectTimeExplicit` 激励铝板，`cp`/`cs` 相对误差达机器精度（**`5.87e-16` / `1.46e-16`**），峰值质点速度 `0.0853 m/s`，单程底面到时 **`7.06 µs`**（理论 `7.03 µs`）。
- **2D 斜探头横波折射（`angle_beam_45deg`）**：`28°` PMMA 楔块入射铝块触发纯横波折射（`44.80°`，`θ_c1 = 19.61°`，`θ_c2 = 41.78°`），折射主声束幅值达垂直方向 **`2.69×`**（`0.1388` vs `0.0515 m/s`），第 `40` 帧清晰捕捉横波直击底部 `6 mm` 垂直裂纹尖端（`0.2940 m/s`）。
- **2D 水浸声固耦合（`immersion_water_al` & `immersion_uncoupled_control`）**：`pate` + `elte` + `AcousticStructureBoundaryTimeExplicit`（自动调用 `.selection().all()`），水中峰值声压 `13,632 Pa`，透射铝板 `|v| = 7.231e-4 m/s`；省略耦合节点负对照下铝板 `|v| = 0.0 m/s`。
- **2D Lamb 波色散（`lamb_dispersion_2d`）**：两侧施加 `SymmetrySolid` 抑制有限宽度模态后，`100–400 kHz`（`0.4–1.6 MHz·mm`）全四频点 **A0 最大相对误差 `4.16e-5`（`0.0042%`）**，**S0 最大相对误差 `1.52e-6`（`0.00015%`）**。
- **官方压电声学换能器（`official_piezoacoustic`）**：基于临时副本全新求解 `piezoacoustic_transducer.mph`（`acpr` + `solid` + `es` + `asb1` + `pze1`，约 `9 s`），原生导出 60 kHz 三维剖视声压图 `pg3`（`err=[]`）。
