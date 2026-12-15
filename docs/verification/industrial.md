# Industrial gallery

[中文说明](#中文说明) · [MCP runner](../../examples/18_industrial_gallery.py) · [Field statistics](industrial.csv)

The three inputs come from the COMSOL 6.4 Application Libraries. You need a licensed installation with the corresponding physics and full tutorial files. No vendor models or customer geometry are distributed here.

| Official tutorial | What ran over MCP | What to look for |
| --- | --- | --- |
| [Permanent magnet motor](https://doc.comsol.com/6.4/doc/com.comsol.help.models.acdc.pm_motor_2d_introduction/pm_motor_2d_introduction.html) | 2D stationary electrical angle sweep, 10 poles and 12 slots, 10 A current amplitude | Follow the flux through the stator teeth. Only Study 1 ran. Rotation and cycle losses belong to later studies. |
| [Turbine stator blade](https://doc.comsol.com/6.4/doc/com.comsol.help.models.heat.turbine_stator/turbine_stator.html) | 3D stationary heat transfer and solid mechanics, gas at 1150 K and coolant at 650 K | Compare the cooled passages and the exposed surface. The blade is stationary. The model uses prescribed heat transfer conditions. |
| [Disc brake](https://doc.comsol.com/6.4/doc/com.comsol.help.models.heat.brake_disc/brake_disc.html) | 3D transient heat transfer, initial speed 25 m/s, deceleration magnitude 10 m/s² during 2–4 s | Track the hottest point as frictional heating stops and cooling continues to 12 s. This tutorial does not predict wear. |

## Reproduce

From a checkout, use PowerShell with a fresh output directory per case. Adjust the installation root if needed. Run one model at a time. The stator solve is memory intensive.

```powershell
python -m pip install -e ".[comsol]"
$lib = "D:\COMSOL\COMSOL64\Multiphysics\applications"
$models = @(
    "ACDC_Module\Devices,_Motors_and_Generators\pm_motor_2d_introduction.mph"
    "Heat_Transfer_Module\Thermal_Stress\turbine_stator.mph"
    "Heat_Transfer_Module\Thermal_Contact_and_Friction\brake_disc.mph"
)
foreach ($relative in $models) {
    $case = [IO.Path]::GetFileNameWithoutExtension($relative)
    python examples/18_industrial_gallery.py (Join-Path $lib $relative) --output-dir "outputs/$case"
    if ($LASTEXITCODE) { throw "Solve failed for $case" }
}
```

The client copies each input, connects over MCP stdio, inspects the model, builds the mesh if needed, runs the existing `std1` study and saves `solved.mph` and `tree.json`. Use the original tutorial filenames. The server runs on two cores in client-server mode.

Keep the folder names above. The first command exports the README figures in COMSOL. The next two extract numerical fields and produce a CSV and alternative plots. Use fresh output directories.

```powershell
python examples/18_industrial_native.py outputs outputs/native
python examples/18_industrial_fields.py outputs/pm_motor_2d_introduction outputs/turbine_stator outputs/brake_disc
python examples/18_industrial_plots.py outputs outputs/plots
```

[Field extraction](../../examples/18_industrial_fields.py) uses COMSOL's numerical evaluation on `dset1`. The [plotter](../../examples/18_industrial_plots.py) produces three PNGs and a CSV. The [native exporter](../../examples/18_industrial_native.py) uses COMSOL plot groups on the saved solutions. It selects the motor angle and brake time from the stored coordinates. In the brake tutorial, domains 1 and 2 form the disc and hub. On the 13 mm interface the plot uses `side(1,T)` to read the disc side explicitly. The motor uses material smoothing. The Python plots work offline after field extraction and can differ visually from the native views. The CSV gives sampled extrema before shading, with `pictured=1` identifying the displayed states. The stator's zero axis value is a placeholder for a stationary solution.

## Live results

Windows, COMSOL 6.4 build 293, MPh 1.4.0, 2026-12-15. These are workflow and consistency checks. No mesh convergence study or experimental validation was performed.

| Region | Samples per state | Result |
| --- | ---: | --- |
| [Motor](../images/industrial-motor.png) | 11,778 | 37 angles from 0° through 360° in 10° steps. Peak flux density at 200° was 1.930 T. The sweep maximum was 1.937 T at 170°. White curves are contours of magnetic vector potential Az. |
| [Stator](../images/industrial-vane.png) | 35,133 | Total displacement 0.577–2.694 mm. Temperature 739.18–1149.98 K. No extra deformation scaling. |
| [Disc surface](../images/industrial-brake.png) | 21,404 | 407.74 K at 3.40 s. The pad is hidden to expose the rubbing surface. |
| Pad | 9,142 | 460.08 K at 2.80 s. The pad has separate nodes even where its coordinates coincide with the disc. |
| Radial line | 1,001 | 405.41 K at 3.40 s, using evenly spaced points from (0, 0, 0.0129) to (−0.047, 0.1316, 0.0129) m. |

**Open discrepancy.** The brake tutorial reports approximately 430 K on the line in Figure 6. The sampled maximum here is about 24.6 K lower (5.7% relative to 430 K). It falls outside a 5% comparison band chosen for this review after the run. The cause remains unresolved. The lowest disc surface sample also briefly fell below the 300 K initial temperature. Treat the plots as examples of the workflow.

The brake calculation used 51 output times. The disc surface is the exterior of the evaluated tetrahedra after excluding pad elements by centroid (z > 13 mm and y > 80 mm). This selection assumes the original tutorial geometry. Interface temperatures are kept separate. The plotting mesh can have more tetrahedra than the solver mesh.

[Offline checks](../../tests/unit/test_industrial_gallery.py) verify the archived CSV, including finite extrema, motor endpoint agreement within 0.00001 T, the initial 300 K within 0.01 K and a final temperature below each sampled brake peak. Regression tolerances for rounded values do not establish physical accuracy.

## 中文说明

使用上方 PowerShell 命令，在已授权的 COMSOL 6.4 工作站运行。需要安装对应物理场模块和完整版官方教程。请保留模型文件名，按顺序运行，每次指定新目录。涡轮静叶热应力求解内存占用较高。仓库不分发官方 MPH 文件。

示例 18 通过 MCP stdio 打开副本，检查模型、按需构建网格、求解已有研究 `std1` 并另存。随后用 MPh 重开求解文件。首页采用 `18_industrial_native.py` 导出的 COMSOL 原生图。电机按材料平滑显示，制动盘保留域 1、2，在 13 mm 接触面用 `side(1,T)` 明确读取盘侧温度。另可导出场数据，离线生成统计表和 Python 对照图。CSV 中 `pictured=1` 标出首页展示的工况。三项均在 Windows、COMSOL 6.4 build 293、MPh 1.4.0、双核客户端与服务器模式下运行。

- **永磁电机**采用 10 极 12 槽模型，电流幅值为 10 A。初始电角度从 0° 到 360°，步长 10°。图示 200° 时磁通密度峰值为 1.930 T，白线为磁矢势 Az 等值线。扫描峰值为 170° 时的 1.937 T。本次未运行同步旋转和周期损耗研究。
- **涡轮静叶**采用 1150 K 燃气和 650 K 冷却介质的稳态热应力模型。温度范围为 739.18–1149.98 K，图中总位移为 0.577–2.694 mm，未额外放大变形。换热条件由教程指定。
- **盘式制动器**初速为 25 m/s，2–4 s 以 10 m/s² 减速，计算到 12 s，共 51 个输出时刻。隐藏摩擦片后，制动盘外表面在 3.40 s 达到 407.74 K。摩擦片在 2.80 s 达到 460.08 K。接触两侧即使坐标相同，也分别统计。离线对照图按原模型几何剔除形心满足 z > 13 mm 且 y > 80 mm 的摩擦片单元，保留轮毂。

**制动盘测线偏差待查。** 在摩擦面下方 0.1 mm 处，按上表端点均匀取 1,001 点，峰值为 405.41 K，较教程图 6 的约 430 K 低约 24.6 K（5.7%），超出本次复核时选用的 5% 参考范围。盘面最低温度也曾短暂低于初温 300 K。暂未确定原因。三项结果用于展示求解与后处理流程，尚未完成网格收敛和实验验证。离线测试只检查已归档的数据与页面数值。
