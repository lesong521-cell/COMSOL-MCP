# Air-battery cathode mass transport (`DilutedSpecies` + `SecondaryCurrentDistribution`)

[中文说明](#中文说明) · [1D Air Cathode CSV](air-cathode-1d.csv) · [2D Rib-Channel CSV](air-cathode-2d.csv) · [3D Rib-Channel CSV](air-cathode-3d.csv) · [No-coupling control CSV](air-cathode-no-coupling.csv)

All three topologies (`air_cathode_1d`, `air_cathode_2d`, `air_cathode_3d`) build and solve via `air_cathode_build` and `air_cathode_analyze`, coupling **oxygen diffusion in a porous gas diffusion layer (GDL, `DilutedSpecies`)** with **concentration-dependent oxygen reduction reaction (ORR) kinetics (`SecondaryCurrentDistribution`, `ConcentrationDependentKinetics`)** across a single native COMSOL `Stationary` `auxiliary_sweep` preceded by `CurrentDistributionInitialization`. The recorded runs used Windows, COMSOL 6.4.0.293, MPh 1.4.0, Python 3.14.2 and two solver cores in `client-server` mode on 2026-12-13.

![COMSOL 6.4 2D air-battery cathode mass transport contour maps showing porous GDL O2 concentration with flux streamlines, O2 diffusive flux magnitude, electrolyte potential with ionic current streamlines, and electrolyte current density shift toward the air channel at E_cell = 1.0 V](../images/comsol-air-cathode-mass-transport.png)

![COMSOL 6.4 3D rib-channel air-battery cathode isometric surface cloud map showing 3D porous GDL O2 concentration and 3D electrolyte current density magnitude at E_cell = 1.0 V](../images/comsol-air-cathode-3d.png)

## Reproduce

Use the source checkout on a workstation with COMSOL Multiphysics and the Electrochemistry / Battery Design / Chemical Reaction Engineering modules licensed:

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
python examples/17_air_battery_cathode.py --live --mode air1d --output-dir outputs/bench17_air1d
python examples/17_air_battery_cathode.py --live --mode air2d --output-dir outputs/bench17_air2d
python examples/17_air_battery_cathode.py --live --mode air3d --output-dir outputs/bench17_air3d
python examples/17_air_battery_cathode.py --live --mode no_coupling --output-dir outputs/bench17_nocouple
```

For license-free execution over a real MCP stdio subprocess, omit `--live` and pass `--mcp-stdio`:

```bash
python examples/17_air_battery_cathode.py --backend mock --mode air2d --mcp-stdio --output-dir outputs/mock_air2d
```

## Conservation & analytical checks (COMSOL 6.4.0.293)

| Topology | Sweep (V) | Max O₂ mass error | Max charge error | Analytical / physical check |
| --- | --- | ---: | ---: | --- |
| `air_cathode_1d` (`DilutedSpecies` + `SecondaryCurrentDistribution`) | 1.35 → 0.55 (8 pts) | `4.35e-6` | — | Analytical $j_{\lim} = \frac{4 F D_{\text{eff}} c_{\text{air}}}{L_{\text{gdl}}} = 3863.27\text{ A/m}^2$; `max_c_o2_abs_error = 4.65e-7 mol/m³`, `max_j_rel_error = 3.19e-7`; peak power `0.3050 W/cm²` at `0.85 V` |
| `air_cathode_1d_no_coupling` (negative control, `CO="1"`) | 1.25, 1.05, 0.85 | `6.56e-6` | — | Uncoupled kinetics ignores O₂ depletion: reaches `6609.20 A/m²` (`171.1%` of $j_{\lim}$) and unphysical negative `c_cat = -6.098 mol/m³` at `0.85 V` (`EXPECTED_FAIL`) |
| `air_cathode_2d` (Rib–Channel–Rib GDL, `W_rib=0.6 mm`, `W_ch=0.8 mm`) | 1.30 → 0.55 (6 pts) | `4.45e-4` | `4.45e-4` | Under-rib O₂ starvation caps mean current at `2161.48 A/m²` (`55.9% j_lim_1d`); peak power `0.1789 W/cm²` at `0.85 V`; at `1.00 V` `|J|` shifts from `73.97` to `250.5 mA/cm²` and `|N_O2|` peaks at `15.02 mmol/(m²·s)` at rib edges |
| `air_cathode_3d` (3D Rib–Channel–Rib `2.0 × 2.4 × 0.8 mm`) | 1.30, 1.00, 0.70 (3 pts) | `1.00e-3` | `3.71e-4` | `11,251` mesh nodes (`Normal` `FreeTet`); at `1.00 V` `c_O2` spans `0.282–8.58 mol/m³` and `|J|` shifts `97.8–245 mA/cm²` beneath the channel; mean `j` reaches `2297.54 A/m²` at `0.70 V` |

### COMSOL 6.4 Java API traps discovered & handled automatically

During live COMSOL 6.4.0.293 verification, several mass-transport API discrepancies in prior static registries were identified and fixed in `guardrails/registry.py`:

1. **Physics interface tags**: COMSOL 6.4 uses `DilutedSpecies` (not `TransportOfDilutedSpecies`), `ConcentratedSpecies` (not `TransportOfConcentratedSpecies`), and `Brinkman` (not `BrinkmanEquations`). `physics_add` now maps the legacy names automatically.
2. **`DilutedSpecies` feature & array overloads**: Boundary molar flux uses `FluxBoundary` (not `Flux`), domain transport uses `Fluid` (`cdm1`), diffusivity `D_c` expects a 9-element tensor string array (`D_c_mat="userdef"`), and `species` requires `String[]` (`["1"]`) rather than `boolean[]`.
3. **Concentration-dependent ORR kinetics**: `SecondaryCurrentDistribution` `ElectrodeReaction` uses `ElectrodeKinetics="ConcentrationDependentKinetics"` with `CO` and `CR` (no underscores; `C_O`/`C_R` throw unknown parameter).
4. **Conservative 2D boundary O₂ flux**: Integrating `tds.ntflux_c` (weak-form normal total flux) on the air-channel Dirichlet inlet matches Faraday O₂ consumption $|I_{\text{cat}}|/(4F)$ within `0.0445%`, whereas raw gradient `-tds.tflux_cy` exhibits ~21% discretization error near rib/channel corners.

## 中文说明

三个空气电池正极传质拓扑（`air_cathode_1d`、`air_cathode_2d`、`air_cathode_3d`）均可通过 `air_cathode_build` + `air_cathode_analyze` 两步工具调用完成建模、原生辅助扫描求解（`CurrentDistributionInitialization` + `Stationary` `auxiliary_sweep`）与守恒校验。上述 CSV 数据于 2026-12-13 在 Windows 平台实机实测采集（COMSOL 6.4.0.293、MPh 1.4.0、Python 3.14.2、`client-server` 模式）。

- **一维空气正极传质 (`air_cathode_1d`)**：300 µm 多孔气体扩散层（$D_{\text{eff}} = 3.5 \times 10^{-7}\text{ m}^2/\text{s}$，$c_{\text{air}} = 8.58\text{ mol/m}^3$）耦合 500 µm 碱性电解质，理论极限电流密度 $j_{\lim} = \frac{4 F D_{\text{eff}} c_{\text{air}}}{L_{\text{gdl}}} = 3863.27\text{ A/m}^2$（$0.3863\text{ A/cm}^2$）。在 1.35 → 0.55 V 放电扫参中，催化层表面氧浓度与一维耦合解析解最大绝对误差 **$4.65 \times 10^{-7}\text{ mol/m}^3$**，电流密度最大相对误差 **$3.19 \times 10^{-7}$**，法拉第 $\text{O}_2$ 质量守恒误差 **$\le 4.35 \times 10^{-6}$**，峰值功率密度 **$0.3050\text{ W/cm}^2$**（0.85 V）。
- **无浓度耦合负对照 (`no_coupling`, `CO="1"`)**：关闭 ORR 浓度依赖后，0.85 V 下电流飙升至 **$6609.20\text{ A/m}^2$（达 $j_{\lim}$ 的 $171.1\%$）**，催化层 $\text{O}_2$ 浓度跌为非物理负值 **$-6.098\text{ mol/m}^3$**，按预期未通过校验（`EXPECTED_FAIL`）。
- **二维肋-流道空气正极 (`air_cathode_2d`)**：固体集流肋（$W_{\text{rib}} = 0.6\text{ mm}$）阻挡 $\text{O}_2$ 垂直扩散，仅中间 $0.8\text{ mm}$ 空气流道开放 `Concentration` 供氧。1.00 V 满幅云图展示 GDL 氧浓度梯度（$0.2778\text{–}8.58\text{ mol/m}^3$）、肋-流道拐角扩散通量热点 $|N_{\text{O}_2}|$（$0.4357\text{–}15.02\text{ mmol}/(\text{m}^2\cdot\text{s})$）及电解液电流密度向流道集中（$73.97 \to 250.5\text{ mA/cm}^2$）；表观极限电流降至 **$2161.48\text{ A/m}^2$（1D $j_{\lim}$ 的 $55.9\%$）**，峰值功率 **$0.1789\text{ W/cm}^2$**；基于弱形式守恒通量 `tds.ntflux_c` 的全电压点 $\text{O}_2$ 质量守恒与电荷守恒相对误差均 **$\le 4.45 \times 10^{-4}$（$0.045\%$）**。
- **三维肋-流道空气正极 (`air_cathode_3d`)**：$2.0 \times 2.4 \times 0.8\text{ mm}$ 三维双层结构（`11,251` 节点 `FreeTet` 网格），1.30 / 1.00 / 0.70 V 原生辅助扫描全通过：1.00 V 立体表面云图清晰展示 GDL 氧气浓度（$0.282\text{–}8.58\text{ mol/m}^3$）与电解液电流密度（$97.8\text{–}245\text{ mA/cm}^2$），全点电荷守恒误差 **$\le 3.71 \times 10^{-4}$**、法拉第 $\text{O}_2$ 质量守恒误差 **$\le 1.00 \times 10^{-3}$**。
- **COMSOL 6.4 传质接口实机踩坑与自动护栏**：实测发现旧静态表中的 `TransportOfDilutedSpecies`、`TransportOfConcentratedSpecies`、`BrinkmanEquations` 在 6.4 均报未知接口，真实 Java 标签为 `DilutedSpecies`、`ConcentratedSpecies`、`Brinkman`；边界通量为 `FluxBoundary` 且 `species` 须传字符串数组 `["1"]`；ORR 浓度动力学枚举为 `ConcentrationDependentKinetics`（参数为无下划线的 `CO`/`CR`）。现已全部写入护栏自动纠偏。
