# Which solution produced this field?

[中文说明](#中文说明) · [Live test](../../tests/integration_live/test_comsol64_live.py) · [Chip example](../../examples/07_chip_tsv_thermal.py)

On 2026-12-12 we ran the source checkout on Windows with COMSOL 6.4.0.293, MPh 1.4.0, Python 3.12.14 and two solver cores in client-server mode. The selectors below are available in the source checkout after 0.4.0.

## Two studies in one model

A steel cantilever measuring 100 × 20 × 20 mm has a fixed face and a transverse end traction of −100 kPa. We solved the stationary problem and then a second study at 10 and 20 Hz. On this model, calling MPh without a dataset after both solves still returned the stationary field. The [MPh API](https://mph.readthedocs.io/en/stable/api/mph.Model.html) uses the default dataset when the caller omits it.

| Study | Dataset in this run | Inner index | Peak `abs(w)` in µm |
| --- | --- | ---: | ---: |
| Stationary | `dset1` | 1 | 5.063538 |
| 10 Hz | `dset2` | 1 | 5.063729 |
| 20 Hz | `dset2` | 2 | 5.064302 |

This test checks **result selection**. It does not establish the accuracy of a dynamic beam model. It also checks that the first frequency's CSV peak agrees with the selected sample to a relative tolerance of 10⁻⁷, and that the static result is recoverable after saving and reopening.

1. Call `model_preflight_check` before solving. Use a fresh study tag when the type changes. The MCP name `FrequencyDomain` maps to the [native Frequency step](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_api_solver.51.69.html).
2. Call `model_manage` with `action="inspect"` and the model ID. Read `data.tree.solution_datasets`. Tags depend on the model.
3. Pass the same selectors to both tools. For the first frequency in this example, use these arguments for `field_evaluate`, replacing the model ID.

```json
{"model_id":"YOUR_MODEL_ID","expr":"abs(w)","unit":"um","dataset_tag":"dset2","solution_index":1}
```

For `result_export`, add `"format":"csv"` and an `output_path` inside the configured workspace. Both responses identify the study, solution, dataset and one-based sample index. When no dataset is supplied, the server looks for one solved dataset belonging to the last study it ran. On reopen, multiple solved datasets require an explicit choice. A saved historical solution may predate later parameter edits.

Without an index, statistics and exports use the last sample. Probe history follows the node index nearest the target in that last sample, so its location may change on a moving mesh. The mean is the arithmetic mean of finite nodal values. Select `abs()`, `real()` or `imag()` for fields with a nonzero imaginary part. Only direct solution datasets with at most one outer case are supported. Mock supplies one synthetic sample in `dset1`.

## Split chip faces

The 60 × 60 × 5 µm die has a cylindrical partition of radius 2.5 µm. **Both domains use silicon** with constant conductivity 130 W/(m·K). The sides are insulated, the bottom is at 300 K and the top receives 10⁶ W/m². The full-face analytical profile is `T(z) = 300 + 10⁶ z / 130` in kelvin with `z` in metres. Each end covers 3.6 × 10⁻⁹ m². The two runs differ in the applied boundary selections.

| Exported nodes (gzip CSV) | Bottom IDs | Top IDs | Max absolute error | Points over 0.001 K |
| --- | --- | --- | ---: | ---: |
| [Original partial coverage](chip-partial.csv.gz) | 3 | 4 | 0.01476154 K | 7,136 / 24,673 |
| [Both complete faces](chip-full.csv.gz) | 3, 8 | 4, 9 | 0.00000500 K | 0 / 24,673 |

The first run omitted the circular faces and therefore solved a different boundary-value problem. The corrected example selects every end patch by position and checks the combined area before solving. Residuals include CSV rounding. This control omits copper and contact resistance. It measures agreement with the homogeneous solution.

## Reproduce

From the repository root, the first two commands install the test dependencies and check the published fields offline. The remaining commands require a licensed workstation.

```bash
python -m pip install -e ".[dev]"
python -m pytest tests/unit/test_benchmark_inputs.py -q
python -m pip install -e ".[dev,comsol]"
python -m pytest -m live_comsol tests/integration_live -k study_dataset_selection -v
python examples/07_chip_tsv_thermal.py --live --output-dir outputs/chip-check
python examples/06_parametric_sweep.py --live --param L --values 0.05,0.1 --unit m --field T --field-unit K --output-dir outputs/length-sweep
```

Example 06 solves once per parameter. With `--model-path`, an input outside the output directory is copied there. Keep that copy alongside the replay script. Check external file references before using models that rely on relative paths.

The [16-case matrix](comsol-64-windows.md) reproduced all published numerical entries and pass flags, excluding timing. The 36-element beam still exceeded 3% with 3.44% error. The [three electrical heating cases](multiphysics.md) passed at their original tolerances. The two chip runs and the study-selection check are reported separately.

## 中文说明

同一根钢梁先求稳态，再在第二个研究中求 10 Hz 与 20 Hz。实机上，直接调用 MPh 的默认数据集仍会读到稳态解。新版取值和导出默认查找最近求解的研究。若重开的模型有多个解数据集，请先用 `model_manage(action="inspect")` 查看 `data.tree.solution_datasets`，再按上表传入 `dataset_tag` 与从 1 开始的 `solution_index`。旧数据集可能对应旧参数。多外层工况暂不支持，可用示例 06 逐个求解。

复数场请明确指定幅值、实部或虚部。省略解序号时，统计量和导出使用最后一帧。探针历史追踪末帧最近节点的编号，移动网格下该节点的位置可能变化。梁的这项测试验证取值、导出和重开时能选对结果，尚未独立验证动力学精度。

示例 07 验证均匀硅片导热。旧版漏掉上下两个圆形端面，导致 7,136 个节点相对完整端面解析解超出 0.001 K。补全后 24,673 个节点均达标。上表给出了两份原始导出。解压后四列依次为以米计的 x、y、z 坐标和以 K 计的温度。两个分区均按硅计算，未考虑铜填充和接触热阻。
