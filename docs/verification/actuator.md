# Electrothermal actuation in a 3D polysilicon microactuator

[中文说明](#中文说明) · [MCP example](../../examples/15_thermal_actuator.py) · [Coupling readback](actuator-tree.json) · [Peak values](actuator.csv)

The [COMSOL Application Gallery model 8493](https://www.comsol.com/model/thermal-actuator-parameterized-8493) drives two thin arms electrically. Joule heating makes them expand more than the cold arm, bending the actuator. The [6.4 tutorial](https://doc.comsol.com/6.4/doc/com.comsol.help.models.mems.thermal_actuator_tem_parameterized/thermal_actuator_tem_parameterized.html) describes the geometry and materials. This example automates an existing model through MCP stdio. Supply your own licensed, runnable copy. The repository excludes vendor model files.

## Reproduce

Use the repository development environment with MPh and a licensed COMSOL 6.4 installation. Replace the path below with the full model from the Application Libraries. Download the complete file there if only a preview is installed. Choose a new output directory for each run.

```powershell
python examples/15_thermal_actuator.py "D:\COMSOL\COMSOL64\Multiphysics\applications\Structural_Mechanics_Module\Thermal-Structure_Interaction\thermal_actuator_tem_parameterized.mph" --output-dir outputs/actuator
```

The script copies the model, inspects the native interfaces and solves stationary study `std1` after rebuilding geometry and mesh for each `DV`. It reads solution 1 from the study dataset. Each column after the input voltage is a separate nodal maximum. The maxima need not occur together. The output folder includes the initial tree, summary CSV and a solved copy at 5 V.

## Live results

[![5 V COMSOL Desktop views of potential (V), temperature (K), displacement (µm) and von Mises stress (MPa)](../images/actuator-5v.png)](../images/actuator-5v.png)

At 5 V, compare the hot arms in the upper right with displacement in the lower left. The lower right shows localized stress. Each view has its own color scale.

Windows, COMSOL 6.4 build 293, MPh 1.4.0, two cores, client-server, 2026-12-14. Source SHA-256 for this installation is `07a6637a8a57302f12c88bdf61ffd3e5bf76d4d9774bdcf1542a2a830d3c3e04`.

| Drive (V) | V max (V) | T max (K) | solid.disp (µm) | solid.mises (MPa) | ec.Qh (W/m³) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 0 | 293.15 | 0 | 0 | 0 |
| 2.5 | 2.5 | 355.8942 | 0.3649595 | 25.33712 | 5.615146e+12 |
| 5 | 5 | 543.9163 | 1.464037 | 100.9574 | 2.244427e+13 |

All three cases passed the checks below. Each mesh contained 102,158 elements. Finite samples for V, T, displacement, stress and heating respectively were [25024, 25024, 25024, 25024, 25024] at 0 V, [25024, 25024, 25024, 25258, 25132] at 2.5 V and [25024, 25024, 25024, 25258, 25132] at 5 V.

The checks require active electromagnetic heating (`ec → ht`) and thermal expansion (`ht → solid`), each with seven selected domains. Peak potential must match the input within 1 mV. At zero drive the temperature must be within 0.01 K of 293.15 K, with displacement ≤ 0.0001 µm, von Mises stress ≤ 0.01 MPa and resistive heating ≤ 1 W/m³ in absolute value. All four responses must increase across the sweep. These are workflow and trend checks. Peak stress can depend strongly on mesh and constraints. No mesh convergence, independent accuracy estimate or experimental validation is claimed.

## 中文说明

[示例 08](multiphysics.md)验证导体焦耳热，[示例 04](comsol-64-windows.md)验证给定温差下的铝棒伸长。示例 15 在同一个三维微执行器内改变电压，观察双热臂受热后相对冷臂产生的差异膨胀。MCP 读回了两个启用的原生耦合节点，电磁加热连接电流与传热，热膨胀连接传热与固体力学，两项各选中 7 个域。

按上方命令提供本机完整版模型，使用新输出目录。脚本在副本上运行，输出初始模型树、三档峰值 CSV 和最后一档的已求解 MPH。表中各列分别取电势、温度、总位移、von Mises 应力和体积焦耳热源的节点最大值，各峰值可能位于不同位置。总位移峰值不能直接当作指定端点的行程。

三档均通过下列检查。每档网格为 102,158 个单元，各场的采样点数见上表下方。电势允许误差为 1 mV。0 V 时，温度与 293.15 K 相差不超过 0.01 K，位移、应力与热源的绝对值上限依次为 0.0001 µm、0.01 MPa、1 W/m³。随电压增大，四项响应均应逐档增加。离线测试只检查记录和判据。真机算例验证已有模型的调用与响应趋势，尚未做网格收敛、独立精度对照或实验验证。
