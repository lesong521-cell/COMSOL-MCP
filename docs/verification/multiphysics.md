# Coupling checks on COMSOL 6.4.0.293

[中文说明](#中文说明) · [Final CSV](joule.csv) · [Default solver CSV](joule-default.csv) · [Java run and control](../../examples/java/README.md)

Run on Windows with Python 3.12.14, MPh 1.4.0 and two solver cores on 2026-12-12. The three electrical cases are separate from the [original 16 cases](comsol-64-windows.md). All are steady state. Only 6.4 was installed. COMSOL 6.1, 6.2 and 6.3 have selector, mismatch and offline workflow coverage. They still need licensed runs.

![Temperature across a 100 mm bar driven at 0, 1 and 2 volts](../images/joule-heating.svg)

## Electrical heating

[Example 08](../../examples/08_joule_heating.py) builds three independent models over MCP stdio. Each has a 100 × 20 × 20 mm conductor, 300 K end faces and insulated sides. One end is grounded and the other is at `V₀`. Conductivities are constant at `σ = 1000 S/m` and `k = 10 W/(m·K)`. Electric Currents supplies a [resistive heat source](https://doc.comsol.com/6.4/doc/com.comsol.help.acdc/acdc_introduction.02.02.html) to Heat Transfer. Temperature does not feed back into conductivity.

For `s = x/L`, the exact solution is `V = V₀s`, `q = σ(V₀/L)²` and `T = 300 K + σV₀²s(1−s)/(2k)`. Each normal mesh had 643 elements and 15,191 exported points per field. The markers show samples at the nodes nearest 5 mm intervals. The left-hand schematic interpolates the axial temperature. Its mesh is illustrative.

| Bias | Peak T (K) | Largest T residual (K) | Largest V residual (V) | Uniform source power (W) |
| ---: | ---: | ---: | ---: | ---: |
| 0 V | 299.99998 | 0.0000200 | 0 | 0 |
| 1 V | 312.49998 | 0.0000272 | 0.00000011 | 3.9999992 |
| 2 V | 349.99991 | 0.0000917 | 0.00000024 | 15.9999968 |

The limits apply at every exported point and include CSV rounding. Maximum absolute errors must be within 0.05 K and 0.001 V. Heat source extrema and estimated power must agree within 1% at nonzero voltage. At 0 V the heat source allowance is 1 W/m³, or 0.00004 W over this volume. The initial default solver run missed the zero-voltage temperature limit by 0.0048 K. Enabling `usestol=on` with `stol=1e-6` for all three runs met the original limits.

MCP estimates power from mean nodal `ec.Qh` times volume, valid for this uniform source. The separate Java batch program uses a volume integral and a different mesh. It found 15.997952 W and a 49.9663 K center rise at 2 V. Disabling the coupling reduced the rise to −0.000438 K and failed the check. These checks share the COMSOL solver. They establish agreement with this analytical case, without experimental validation.

## Nonisothermal flow and acoustics

The [live flow test](../../tests/integration_live/test_comsol64_live.py) couples `LaminarFlow` and `HeatTransferInFluids` in one 100 × 20 × 20 mm fluid region with a 300 K inlet and a 310 K outlet at 0 Pa. The probe uses the nearest node at (50.3405, 10.6277, 9.6149) mm, 0.8113 mm from the center. At zero inlet speed the reading was 305.033823 K, 0.000225 K below the linear conduction profile. At 1 µm/s inlet speed the same node reached 304.428509 K and peak speed reached 1.658 µm/s. The test checks the zero-flow profile within 0.01 K, end temperatures within 0.01 K and a drop exceeding 0.1 K relative to conduction at that node. This checks advective response. A full CFD accuracy study would require mesh refinement and independent flow references.

The acoustic–structure check created `AcousticStructureBoundary` and inspected its two bindings. The single-domain probe lacked a valid fluid–solid boundary. The [separate duct example](acoustics-sofc.md) checks pressure acoustics alone. A coupled acoustic–structure solve remains unverified. A node can also be [disabled for a study step](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_api_solver.51.59.html). Check the selected entity count and the actual fields.

## Reproduction

Use the source checkout, a new output directory and a new process for each release. The [MPh session](https://mph.readthedocs.io/en/stable/api/mph.start.html) is process-wide. Replace `6.4` with the installed release. The server checks the Java major and minor version, including for an attached client. The full version string is reported for the record. Availability of a module or a floating seat still depends on the installation and license.

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
python examples/08_joule_heating.py --live --comsol-version 6.4 --export-java --output-dir outputs/joule
python examples/05_live_verification_matrix.py --case coupled_100K --comsol-version 6.4 --output-dir outputs/expansion
node examples/joule-report.mjs outputs/joule outputs/joule/figure.svg
```

The last command needs Node.js only to redraw the figure. Omit both `--live` and `--export-java` for an offline exercise. Mock rows are labeled `MOCK_ONLY` and have no numerical pass criteria. To run the live suite against a pinned version in PowerShell use the following commands.

```powershell
$env:COMSOL_MCP_COMSOL_VERSION = "6.4"
python -m pytest -m live_comsol tests/integration_live -vs
```

## MCP calls

Use these `multiphysics_add` arguments after adding the physics. Each distinct model needs its own pair of interfaces. Supply the model ID and a unique tag. If exactly one matching interface exists, the server can infer its tag.

| Coupling | Example options | Java target |
| --- | --- | --- |
| `ThermalExpansion` | `{"solid_tag":"solid","temp_expr":"T","Tref":"300[K]"}` | `SolidMechanics/lemm1` strain feature |
| `JouleHeating` | `{"ec_tag":"ec","heat_tag":"ht"}` | `ElectromagneticHeating` with `ConductiveMedia` and `HeatTransfer` |
| `NonIsothermalFlow` | `{"flow_tag":"spf","heat_tag":"ht"}` | `NonIsothermalFlow` with `LaminarFlow` and `HeatTransferInFluids` |
| `AcousticStructureBoundary` | `{"acoustic_tag":"acpr","solid_tag":"solid"}` | `AcousticStructureBoundary` with separate acoustic and solid regions |

`model_preflight_check` flags zero selections for these native domain and boundary couplings. Explicitly call it before `study_solve`. A partial readback is reported as a warning. Inspection of reopened models covers the first component, native coupling nodes and thermal expansion under `lemm1`. It does not reconstruct every material option, boundary or solver setting.

`model_manage(action="export_java", model_id=..., path="Bar2V.java")` uses the [native COMSOL export via MPh](https://mph.readthedocs.io/en/stable/api/mph.Model.html). Choose a new ASCII Java class name in the configured workspace on a filesystem supporting hard links. Check paths and operation history before sharing. Compilation and execution are separate. See the [standalone Java example](../../examples/java/README.md) for local batch commands. Save older models as copies to avoid [upgrading their file format](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_ref_environment.18.16.html) in place.

## 中文说明

- **版本范围**　6.1–6.4 可选，默认 `auto`。本机只发现 6.4.0.293。指定未安装版本会失败。切版请重启服务进程。上方复现命令可直接替换版本号，已发布的 0.4.0 不含新增参数。
- **电热**　导体两端恒温 300 K，侧面绝热绝缘，电导率恒定，属于单向耦合。默认求解设置下 0 V 的温度残差为 0.0548 K，超过 0.05 K。将稳态相对容差收紧至 10⁻⁶ 后，三组均按原判据通过。2 V 时最高温度 349.99991 K。MCP 以均匀热源估算功率，Java 程序另用体积分。禁用耦合的负对照按预期失败。
- **流热**　入口静止时，距几何中心 0.8113 mm 的最近节点为 305.033823 K。入口速度为 1 µm/s 时，同一节点降至 304.428509 K。已验证流动引起的温度响应，未做完整流场精度和网格收敛验证。
- **声固**　实测创建节点并核对绑定，单一实体的界面选区为空，尚无声固求解结果。[独立声管算例](acoustics-sofc.md#中文说明)只验证压力声学。表中的接口选项可供已有正确分域的模型使用。预检需单独调用。
- **复现与分享**　上方 `--export-java` 会额外导出 `Bar2V.java`，只写新文件，目标文件系统须支持硬链接。分享前检查本地路径与历史操作。脚本、源码和原生模型应分别验证。节点顺序可能随并行度变化，回放脚本保留了请求的版本与核数。
