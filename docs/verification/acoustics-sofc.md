# Pressure acoustics and SOFC polarization

[中文说明](#中文说明) · [Duct CSV](acoustic-duct.csv) · [SOFC CSV](sofc.csv) · [Default reaction temperature CSV](sofc-default-reaction.csv)

Both clients build a 3D model from scratch over MCP stdio. The published runs used Windows, COMSOL 6.4.0.293, MPh 1.4.0, Python 3.12.14 and two cores in client-server mode on 2026-12-12. These are numerical checks against simplified equations. No experimental data or application-library models are required.

![Signed acoustic pressure profiles and SOFC polarization with solver samples over reference curves](../images/acoustics-sofc.svg)

## Reproduce

Use the current source checkout and fresh output directories. The SOFC example uses reaction settings added after 0.5.0. Live runs require licensing for Pressure Acoustics or Secondary Current Distribution respectively.

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
python examples/09_acoustic_duct.py --live --comsol-version 6.4 --output-dir outputs/duct
python examples/10_sofc_polarization.py --live --comsol-version 6.4 --output-dir outputs/sofc
```

Each run writes a summary, field CSVs, a server log and a Python replay script. A failed numerical check returns a nonzero exit code. Live runs also save a solved `.mph`. The duct file contains the three frequencies. The SOFC file retains the final 0.40 V solution. Use the CSVs for earlier points. We ran both generated scripts and reopened both models, checking the three pressure profiles and final current.

For a license-free run install the source with `python -m pip install -e .` and omit `--live` from the example commands. Mock provides one synthetic frequency frame and exercises all eight voltage settings. Its summaries say `MOCK_ONLY` and omit numerical comparisons.

## 09 · Closed-end duct

[Source](../../examples/09_acoustic_duct.py) · [COMSOL frequency-domain equations](https://doc.comsol.com/6.4/doc/com.comsol.help.aco/aco_ug_pressure.05.167.html)

Lossless air fills a 300 × 40 × 40 mm duct at constant density 1.204 kg/m³ and sound speed 343 m/s. A uniform 1 Pa pressure drives the inlet at x = 0. The remaining walls are rigid. For length L and wave number k = 2πf/c, the solution in Pa is

```text
p(x) = cos(k(L − x)) / cos(kL)
```

The three frequencies avoid the poles where cos(kL) vanishes. Use `FrequencyDomain` with `plist="100 200 400"`, then export `real(acpr.p_t)` at one-based indices 1 through 3. At 400 Hz the negative end pressure records a phase reversal. Magnitude alone would hide it.

| Hz | Mean pressure at closed end (Pa) | Reference (Pa) | Largest absolute error anywhere (Pa) |
| ---: | ---: | ---: | ---: |
| 100 | 1.1726632 | 1.1726632 | 0.000000803 |
| 200 | 2.2007113 | 2.2007115 | 0.0000215 |
| 400 | −1.7034540 | −1.7034498 | 0.000178 |

The normal mesh had 264 elements. All 11,239 samples per frequency met the 0.005 Pa limit after CSV rounding. Circles show nodes nearest 25 mm axial intervals. The wall has no structural degrees of freedom. [Acoustic–structure coupling](multiphysics.md#nonisothermal-flow-and-acoustics) remains a separate node-creation check.

## 10 · Isothermal hydrogen SOFC

[Source](../../examples/10_sofc_polarization.py) · [Secondary current distribution and electrode kinetics](https://doc.comsol.com/6.4/doc/com.comsol.help.edecm/edecm_ug_electrochem.06.121.html)

The model solves ionic conduction through a 100 µm thick dense oxide patch with 400 × 400 µm faces. Two equipotential surfaces represent the electrodes. All edges of the active area are insulated. Fixed gas activities enter the reversible potential for H₂ + ½O₂ → H₂O. The example excludes gas depletion, porous electrode transport, thermal gradients and stack losses. Parameters are illustrative and have no cell-specific calibration.

| Input | Value |
| --- | --- |
| Temperature T and assumed standard potential E° at T | 1073.15 K (800 °C), 0.98 V |
| Dimensionless H₂, H₂O and O₂ activities | 0.90, 0.10, 0.21 |
| Ionic conductivity σ | 3 S/m |
| Anode and cathode exchange current densities | 5000 and 2000 A/m² |
| Effective Butler–Volmer reaction | Two electrons, both transfer coefficients set to 1 |
| Stationary relative tolerance | 10⁻⁷ |

The anode is at 0 V and the cathode at U. The equilibrium potentials use 0 and Erev on the same scale. An independent Python bisection solves for j ≥ 0 from the two activation losses and ohmic drop across thickness d. R is the gas constant and F is the Faraday constant.

```text
b = RT/F
Erev = E° + (b/2) ln(aH₂ √aO₂ / aH₂O)
Erev − U = b asinh(j/(2 i₀,a)) + j d/σ + b asinh(j/(2 i₀,c))
φl(x) = −b asinh(j/(2 i₀,a)) − j x/σ
```

Each voltage change via `param_set` invalidates geometry and mesh. The client rebuilds both, runs preflight, solves and exports `phil` and `cd.Ilx` before the next change. On the 3,784-element mesh, all 850 samples of each field must agree within 0.0001 V and max(1 A/m², 0.1% of reference current density). The largest errors across eight points were 6.76 × 10⁻⁹ V and 0.000353 A/m² or less.

Open circuit gave 1.0455153 V and zero current. At 0.50 V the mean current density was 0.955533 A/cm². Multiplying by voltage gives **0.477767 W/cm²**, the highest sampled power density. The uniform current here permits a nodal mean. A nonuniform cell needs area integration. The sweep does not locate a continuous optimum.

### A temperature error that open circuit missed

The [initial run](sofc-default-reaction.csv) explicitly set the surface temperature but left the reaction inputs at their defaults. Open circuit passed. All seven loaded points failed, including 1081.24 A/m² at 1 V against 694.06 A/m². In a separate 1 V check, setting the temperature on the two reactions brought the result to 694.06 A/m².

The final run sets the same temperature on the domain, surfaces and reactions. In `boundary_add` for `ElectrodeSurface`, the `er1.` prefix addresses the default reaction. The generated Python uses `.feature('er1').set(...)`. To reproduce the initial control in a copy of the script, remove the three temperature-related settings (`editModelInputs`, `minput_temperature_src`, `minput_temperature`) from the Electrolyte domain and the two `er1` reactions. Keep the surface inputs. The thresholds stay fixed.

## 中文说明

按[复现命令](#reproduce)从当前仓库源码安装。09 需要压力声学接口，10 需要二次电流分布接口。去掉 `--live` 即可离线走通流程。Mock 的声学只提供一个合成帧，所有 Mock 行均标为 `MOCK_ONLY`。真机运行保存模型、逐点 CSV、汇总、日志和回放脚本。声管模型含三个频点，SOFC 模型只保留最后的 0.40 V 解，其他工况见 CSV。

- **声管**　300 × 40 × 40 mm，入口声压 1 Pa，其余壁面刚性。空气密度 1.204 kg/m³，声速 343 m/s。100、200、400 Hz 分别对应第 1、2、3 个解。每档核对 11,239 个声压实部采样值，最大绝对误差 0.000178 Pa，限值 0.005 Pa。400 Hz 封闭端为 −1.70345 Pa。此处未做声固耦合求解。
- **SOFC**　800 °C 等温氢燃料电池，100 µm 厚致密氧化物电解质，两侧采用 Butler–Volmer 电极反应。固定气体活度，能斯特方程给出开路电压。用一维电压损失方程独立反求电流密度，逐点核对电解质电势和轴向电流密度。电势限值为 0.0001 V，电流密度限值取 1 A/m² 与参考值 0.1% 中的较大者。八点均通过，采样功率密度最高值为 0.478 W/cm²。参数用于示范，未拟合实物，未模拟流道、气体消耗、温度场和电堆。
- **温度对照**　仅设置电极表面温度时，开路点通过，七个带载点全部超差。1 V 单点复核确认，显式设置两侧反应子节点的温度后，电流密度从 1081.24 回到 694.06 A/m²。最终脚本将电解质、电极表面和反应子节点统一设为 1073.15 K，保留原判据。[失败记录](sofc-default-reaction.csv)与[最终结果](sofc.csv)可逐行对照。
