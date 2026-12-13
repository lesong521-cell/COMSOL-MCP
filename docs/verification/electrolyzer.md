# Water electrolysis on COMSOL 6.4

[中文说明](#中文说明) · [3D results](electrolyzer/rib3d.csv) · [Example 13](../../examples/13_electrolyzer_polarization.py) · [Example 14](../../examples/14_electrolyzer_showcase_3d.py)

![Calculated surface current density and temperature on the staggered 3D electrolyte](../images/comsol-electrolyzer-3d.png)

## Where does the current go?

At 2.0 V the central anode supplies **34.8312 mA**. The two offset cathodes together return **34.8280 mA**. The peak sampled temperature is **335.61 K**, 2.46 K above the cooling boundary. The current spreads toward the two outer strips. The highest temperatures lie below the central strip.

Example 14 solves a 6 × 8 × 2.4 mm electrolyte with three adjacent blocks, conductivity 15 S/m and thermal conductivity 0.35 W/(m·K). The anode covers x = 1.8–4.2 mm on the upper face. The cathodes cover the two outer strips on the lower face. The other three patches on these faces are fixed at 333.15 K. Side faces are insulated. Butler–Volmer reactions use exchange currents of 1 and 100 A/m² at anode and cathode, respectively. The equilibrium potentials are 1.23 and 0 V.

The model couples secondary current distribution to heat transfer through electrochemical heating. Rib and channel positions enter as boundary conditions. Flow, bubbles, gas crossover, stack performance and experimental calibration are outside this check. Local peaks can depend on mesh resolution.

### Download the fields

- [Current magnitude in A/m²](electrolyzer/rib3d_jnorm.csv.gz) and [temperature in K](electrolyzer/rib3d_temp.csv.gz) contain x, y, z in metres and the sampled value. Both cover **34,305 unique coordinates**. Current has 34,465 rows and temperature has 34,305. The initial row-by-row check failed. The revised check compares complete sets of coordinates and keeps duplicate samples in the downloads.
- The [full-resolution figure](../images/comsol-electrolyzer-3d.png) uses triangulated exterior faces and averages coincident samples for display only. Its scales span the volume samples. The signed electrode currents come from separate COMSOL surface integrals of `cd.itot`. Integrating the plotted magnitude would lose the sign.
- [Signed integrals and extrema](electrolyzer/rib3d.csv) give **0.00924%** imbalance using 100 × |Ia + Ic| / Ia, below 2%. The live check also requires opposing signs, finite fields and a temperature increase.

## Polarization and voltage losses

![2D fields and the seven-point PEM voltage budget](../images/comsol-electrolyzer-multiphysics.png)

Example 13 sweeps 1.50–2.00 V in 0.10 V steps. Each model produced six increasing positive current densities. These are different demonstration cells with different materials and kinetics. Comparing their absolute performance would be misleading.

| Live export | Operating point or check | Largest deviation | Limit |
|---|---|---:|---:|
| [PEM, 353.15 K](electrolyzer/pem1d.csv) | 180 µm membrane, 10 S/m, 1.1271 A/cm² at 2 V | <0.000001% | 5% |
| [Alkaline, 333.15 K](electrolyzer/alkaline2d.csv) | Opposing mean electrode currents, 30 wt% KOH preset | 0.000164% | 2% |
| [Alkaline line integral](electrolyzer/alkaline2d.csv) | Anode A/m divided by 0.020 m vs mean A/m² | <0.000001% | 2% |
| [2D thermal slab](electrolyzer/scd_thermal.csv) | 2 mm, 10 S/m, peak 336.80 K at 2 V | 2.841% | 5% |

The PEM and slab checks compare the electrolyte potential range against mean current density × thickness / conductivity, relative to that estimate. The slab has nonuniform heating. At 2 V, the potential range is 0.037014 V against 0.035991 V. The uniform slab and staggered 3D cell have different geometries and parameters.

[Seven PEM points](electrolyzer/pem-losses-live.csv) span 1.45–2.05 V. At 2.05 V the model gives 1.3294 A/cm². The activation term is the residual after subtracting equilibrium voltage and electrolyte drop. The voltage ratio is capped at 100% using 1.481 V / cell voltage. Hydrogen flux assumes 100% Faradaic efficiency, |j| / (2F). These are derived quantities, without measured gas output or system efficiency.

## Reproduce

Windows, COMSOL Multiphysics 6.4.0.293, client-server, two cores. Use a licensed installation with Water Electrolyzer, Secondary Current Distribution, Heat Transfer and Electrochemical Heating available. Run from the repository root. The scripts call the Python backend directly. The three live integration tests cover PEM, alkaline and the thermal slab. Example 14 runs the separate 3D checks.

```bash
python -m pip install -e ".[comsol,dev]"
python examples/14_electrolyzer_showcase_3d.py --live --output-dir outputs/3d-live
python examples/13_electrolyzer_polarization.py --live --mode pem1d --output-dir outputs/pem-live
python examples/13_electrolyzer_polarization.py --live --mode alkaline2d --output-dir outputs/alk-live
python examples/13_electrolyzer_polarization.py --live --mode scd_thermal --output-dir outputs/slab-live
python -m pytest -m live_comsol tests/integration_live -k electrolyzer -v
```

Example 14 saves the solved `rib3d.mph`, field CSVs, integrals and both figures locally. Use separate empty output folders for Mock and live runs. Without `--live`, output is synthetic. Run `python -m pytest tests/unit/test_electrolyzer_evidence.py -v` offline to recalculate checks on the committed exports. This does not start a new solver.

## 中文说明

本次在 Windows 上使用 COMSOL 6.4.0.293、客户端与服务器模式、两核运行。[复现命令](#reproduce)中的示例直接调用 Python 后端。三项真机集成测试覆盖一维 PEM、二维碱性和二维电热平板，三维模型由示例 14 另行验收。去掉 `--live` 只生成模拟数据，请分目录保存。

**三维电解质**采用 6 × 8 × 2.4 mm 的三段实体。上表面中间 2.4 mm 为阳极，下表面两侧各 1.8 mm 为阴极，其余三个上下表面区域恒温 333.15 K。电导率 15 S/m，导热率 0.35 W/(m·K)。在 2.0 V 下，两极积分电流为 +34.8312 和 −34.8280 mA，按两极代数和的绝对值除以阳极电流计算，偏差 **0.00924%**，低于 2%。最高采样温度 **335.61 K**，温升约 2.46 K。

[电流密度](electrolyzer/rib3d_jnorm.csv.gz)与[温度](electrolyzer/rib3d_temp.csv.gz)均覆盖 34,305 个不同坐标。首次按行核对失败，原因是电流场多出 160 条重复坐标记录。复跑时改为核对完整坐标集合，原始行全部保留，仅在表面着色时对同坐标值取平均。[两极电流](electrolyzer/rib3d.csv)由 COMSOL 单独对带符号的电极电流密度做面积积分。高清图由导出的场数据绘制。

**极化扫参**共三组，每组六点。上表链接提供原始 CSV。碱性模型两极平均电流密度最大偏差 0.000164%，阳极线积分除以 20 mm 后与面电流密度均值的偏差低于 0.000001%，均低于 2%。PEM 和平板模型以平均电流密度乘厚度再除以电导率估算欧姆压降，最大相对偏差分别低于 0.000001% 和约 2.841%，均低于 5%。另有[七点 PEM 电压分解](electrolyzer/pem-losses-live.csv)，活化损失由电压余额估算，电压效率按 1.481 V 除以槽电压并封顶 100%，理论产氢通量假设法拉第效率为 100%。

模型以交错电极和恒温边界表示肋与流道位置，未求解流动、气泡、气体交叉渗透和电堆。局部峰值可能受网格影响。各算例参数不同，不能据此给技术路线排名。上述结果验证数值一致性，尚无实物标定或实验精度结论。
