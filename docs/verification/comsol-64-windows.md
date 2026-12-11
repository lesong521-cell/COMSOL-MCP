# COMSOL 6.4 live verification on Windows

[中文说明](#中文说明)

**Environment.** COMSOL Multiphysics 6.4.0.293, Python 3.12.14, MPh 1.4.0, JPype 1.8.1, and MCP SDK 1.30.0. An independent MCP client ran the matrix against a Windows stdio server in `client-server` mode with two solver cores. The client built each model, ran preflight, polled an asynchronous solve, and exported nodal data for comparison with the references below.

| Case family | Comparison and tolerance | Result |
| --- | --- | --- |
| Steady conduction | All exported nodes against the linear temperature profile, absolute tolerance 0.001 K | 3/3 passed, maximum residual 5.0 × 10⁻⁶ K |
| Electrostatics | All exported nodes against the linear potential profile, absolute tolerance 0.001 V | 3/3 passed, maximum residual 1.8 × 10⁻⁵ V |
| Cantilever bending | Mean transverse displacement of free-end nodes versus Euler–Bernoulli beam theory, relative tolerance 3% | 4/5 passed. Mesh errors were 3.44%, 0.95%, 0.90%, and 0.67% at 36, 88, 128, and 421 elements. On the 128-element mesh, halving the end load halved the displacement. |
| Thermal expansion | Mean axial displacement of free-end nodes versus `αLΔT/2`, relative tolerance 3%. At zero temperature difference, the maximum absolute axial displacement must be within 0.01 µm. | 5/5 passed. The maximum relative error for nonzero inputs was 0.0603%. The negative input reversed the displacement. |

[All case parameters and results](cases.csv) · [100 K thermal-expansion nodal field](thermal-expansion-100k.csv) · [Repeatability hashes](repeatability.csv)

The exported thermal-expansion field at 100 K contains 15,191 evaluated points. Three runs produced the same SHA-256 for the CSV. Four representative solved `.mph` models were reopened in a new COMSOL session and returned the same node counts and field minima, maxima, and means. The beam and thermal-expansion comparisons use one-dimensional analytical references. The original demonstration reports the maximum displacement magnitude `solid.disp`. The validation matrix uses the mean axial component `u` on the free end for the thermal-expansion comparison. Field residuals for conduction and electrostatics reflect the precision of the exported CSV.

The offline suite passed on Windows with Python 3.10 through 3.14, with 23 tests per version. The licensed live suite passed 8 tests on the Windows COMSOL installation above. The matrix covers idealized steady-state models.

## Reproduce

From the repository root on a licensed COMSOL 6.4 workstation:

```bash
python -m pip install -e ".[dev,comsol]"
python -m pytest -m live_comsol tests/integration_live -v
python examples/05_live_verification_matrix.py --output-dir outputs/live-verification
python examples/05_live_verification_matrix.py --case coupled_100K --output-dir outputs/live-repeat
```

Use a new output directory for each run. The full matrix writes every case to `summary.csv` and returns exit code `1` if any case exceeds its tolerance. The published run retains the coarse-mesh cantilever result above the 3% threshold.

## 中文说明

通过独立 MCP 客户端调用本机 COMSOL 6.4.0.293，实测 4 组 16 个稳态工况，15 个达到预设容差。导热和静电场以同一坐标处的线性解析解对照所有导出节点，最大残差分别约为 **5.0 × 10⁻⁶ K** 和 **1.8 × 10⁻⁵ V**。

悬臂梁 36 单元粗网格超过 3% 容差，88、128、421 单元达到容差。对 128 单元网格施加一半载荷后，端部平均竖向位移由 −133.782 µm 变为 −66.891 µm。热力耦合覆盖负温差、零温差及三档正温差。100 K 工况的自由端平均轴向位移是 **115.069 µm**，一维参考值为 **115.000 µm**。两个独立 stdio 进程和一个本机 HTTP 进程导出的节点 CSV 校验值一致。

![悬臂梁网格加密与误差关系，以及铝棒热膨胀实测与解析对照](verification.png)

[全部工况与结果 CSV](cases.csv) · [100 K 工况节点 CSV](thermal-expansion-100k.csv) · [独立复跑校验值](repeatability.csv) · [复跑命令](#reproduce)
