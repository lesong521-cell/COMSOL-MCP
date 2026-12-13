# Transient fluid–structure interaction in a microchannel

[Example 12](../../examples/12_fsi.py) runs the [COMSOL 6.4 MEMS tutorial](https://doc.comsol.com/6.4/doc/com.comsol.help.models.mems.fluid_structure_interaction/fluid_structure_interaction.html) over MCP stdio. A flexible obstacle bends under fluid loading. The fluid domain follows the motion through the model’s existing ALE mesh. The source file supplies the domains, materials, interface, mesh sequence and solver configuration.

## Reproduce

Use a licensed COMSOL 6.4 installation with the tutorial and its required physics. From a checkout of this release run the following in PowerShell, adjusting the installation path. Use a fresh output directory for each run.

```powershell
python -m pip install -e ".[comsol]"
$model = "D:\COMSOL\COMSOL64\Multiphysics\applications\MEMS_Module\Fluid-Structure_Interaction\fluid_structure_interaction.mph"
python examples/12_fsi.py $model --output-dir outputs/fsi
```

The script copies the tutorial into the workspace and opens only that copy. It checks the 2D component and active `FluidStructureInteractionBC` before and after solving. The reference file reported `Fluid_physics=spf`, `Structure_physics=solid`, `CouplingType=FullyCoupled` and four selected edges. The example checks the interface types without hardcoding edge numbers. It builds the existing mesh, runs preflight and solves `std1` with a reduced output list. The adaptive solver can take additional internal steps. The script saves `solved.mph` locally and writes `summary.csv` after the checks pass. No COMSOL model files are distributed.

## Live check

Windows, COMSOL 6.4.0.293, two cores, client-server mode. The installed source file’s SHA-256 was `d9183fd5d162e9f0a7a5c40b0c9f110c743985292d4f4f986315350768606efb`.

The mesh contained 7,465 elements. The run used the tutorial inlet parameter `U = 3.33[cm/s]` and channel height `H = 100[um]`.

| Time (s) | Speed (m/s) | Displacement magnitude (µm) | Solid x (µm) | Fluid mesh x (µm) |
| ---: | ---: | ---: | ---: | ---: |
| 0 | 8.79 × 10⁻⁹ | 3.74 × 10⁻⁷ | 3.74 × 10⁻⁷ | 3.74 × 10⁻⁷ |
| 0.215 | 0.176308 | 15.369456 | 15.126547 | 15.126547 |
| 4 | 0.088204 | 8.264092 | 8.222246 | 8.222246 |

All three samples passed the checks below. These are selected times, not a search for a temporal peak.

[Recorded values](fsi.csv) are spatial maxima at each requested time. The speed is `spf.U`, displacement magnitude is `solid.disp` and horizontal displacement is `u_solid`. For the moving mesh, the expression `if(isdefined(spf.U),x-X,0[m])` measures horizontal coordinate change in the flow region and contributes zero elsewhere. Each field is evaluated separately on its own valid nodes.

The check requires finite values at the requested times. Each initial maximum must be within 10⁻⁶ of zero in the reported unit. Each response at 0.215 s must exceed the response at 4 s, which must exceed the absolute initial value. The two positive horizontal maxima must agree within 5% relative to the larger magnitude. This is a consistency check for this tutorial. Spatial maxima can occur at different points. The check does not quantify pointwise interface error, conservation or agreement with an independent solution.

## 中文说明

示例 12 通过 MCP 打开本机自带的二维微通道模型副本，检查层流、固体力学、双向耦合模式和 4 条界面边，沿用模型的 ALE 动网格与研究设置。按上面的命令运行，每次指定新目录。目录中保留模型副本、求解后的 `solved.mph` 和通过检查后生成的 `summary.csv`。

表中数据是各时刻的空间最大值。核对初始值、0.215 s 到 4 s 的回落趋势，以及流体网格和固体水平位移最大值的相对差是否在 5% 内。两者峰值位置可能不同，5% 是该算例的一致性判据，不能作为仿真精度或逐点界面误差。本次范围限于已配置的模型，未验证从零创建任意流固耦合和动网格。离线测试只检查数据及错误分支。
