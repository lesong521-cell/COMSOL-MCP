# comsol-mcp

在 Codex、Claude Code、Cursor 等 MCP 客户端中建立、求解和查看 **COMSOL Multiphysics** 模型。有 COMSOL 许可证可启用真机后端，也可以先用 Mock 模式离线试跑完整流程。

[![CI on main](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml) [![COMSOL 6.4 benchmark](https://img.shields.io/badge/COMSOL-6.4%20verified-167a68)](#comsol-64-真机算例) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-316192)](pyproject.toml) [![MIT License](https://img.shields.io/badge/license-MIT-62449c)](LICENSE)

[快速开始](#快速开始) · [真机验证结果](#真机验证结果) · [发行版](https://github.com/lesong521-cell/COMSOL-MCP/releases) · [English](README.md)

![三维稳态导热的 Mock 动态演示，包括连接 MCP、选择边界、求解前预检和导出温度场](docs/images/mock-mcp-demo.gif)

*独立 Python 客户端通过 stdio 调用 MCP 服务。Mock 模式无需安装 COMSOL，演示中的场值为合成结果。*

## 真机验证结果

在 Windows 与 COMSOL 6.4.0.293 环境中，独立 MCP 客户端完成了稳态导热、静电、悬臂梁弯曲和热力耦合 **4 组共 16 个工况**，其中 **15 个达到设定容差**。

- 悬臂梁粗网格的梁端位移误差为 **3.44%**，超过 3% 容差。加密到 421 个单元后，误差降至 **0.67%**。
- 两端温差为 100 K 时，铝棒自由端平均轴向位移为 **115.069 µm**，一维参考值为 **115.000 µm**。两个独立 stdio 进程与一个本机 HTTP 进程导出的节点 CSV 完全一致。
- **8 项 COMSOL 实机回归测试全部通过**，其中包含 Windows stdio 启动 JVM 的修复验证。4 个代表性模型重开后，场值统计与保存前一致。

[实验方法与结果图](docs/verification/comsol-64-windows.md#中文说明) · [16 个工况汇总 CSV](docs/verification/cases.csv) · [复现脚本](examples/05_live_verification_matrix.py)

## 快速开始

### 1. 安装并检查命令行

从 [GitHub Release](https://github.com/lesong521-cell/COMSOL-MCP/releases/tag/v0.3.0) 安装 wheel：

```bash
python -m pip install https://github.com/lesong521-cell/COMSOL-MCP/releases/download/v0.3.0/comsol_mcp-0.3.0-py3-none-any.whl
comsol-mcp doctor --backend mock
```

包在 [PyPI](https://pypi.org/project/comsol-mcp/) 上架后，也可以运行 `python -m pip install comsol-mcp` 安装。

从源码安装并复跑上方的动态演示：

```bash
git clone https://github.com/lesong521-cell/COMSOL-MCP.git comsol-mcp
cd comsol-mcp
python -m pip install .
python examples/00_mock_mcp_demo.py
```

演示将温度场 PNG、节点 CSV 和 `mph` Python 脚本写入 `outputs/mock-demo/`。在已有 COMSOL 许可证的工作站上，从 PyPI 安装 `comsol-mcp[comsol]` 或从源码安装 `.[comsol]`，再运行 `comsol-mcp doctor --check-live` 检查真机环境。

### 2. 接入 OpenAI Codex CLI

```bash
# Offline
codex mcp add comsol-mock -- comsol-mcp serve --backend mock

# Live, on a COMSOL workstation
codex mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

或在 `~/.codex/config.toml` 中写入（详见 [integrations/codex/config.toml.example](integrations/codex/config.toml.example)）：

```toml
[mcp_servers.comsol]
command = "comsol-mcp"
args = ["serve", "--session", "client-server", "--cores", "4"]
```

建议同时把 [integrations/codex/SKILL.md](integrations/codex/SKILL.md) 放入 `~/.codex/skills/`，引导 Codex 按「体检 → 建模 → 求解前预检 → 求解 → 后处理」的稳健顺序工作。

远程连接时，使用 HTTPS 反向代理或 SSH 隧道传输令牌。每个服务进程适用于一个信任域，持有共享令牌的客户端可以访问该进程中的模型和任务。详见[安全说明](SECURITY.md)。

## 适合用来做什么

- **施加边界条件前先查找几何面。** 空间边界目录返回面编号、包围盒、质心和 `x_min` 等位置标签。创建命名选择集后，可查看实际匹配数量。
- **按 COMSOL 6.4 已验证的方式建模和求解。** 默认使用 `client-server` 运行传热，处理已验证的 Java 标签与 JPype 类型，并支持求解前预检。
- **复现和分享结果。** 可以导出可独立运行的 `mph` Python 脚本、节点 CSV 和 PNG 场切片。

## COMSOL 6.4 真机算例

![COMSOL 6.4 铝棒稳态热膨胀结果，左为温度场，右为位移幅值场](docs/images/comsol-thermal-expansion.png)

*COMSOL 6.4.0.293 真机求解结果。试件尺寸为 100 × 20 × 20 mm，图中在未变形几何上显示温度和位移幅值，每个场均导出了 15,191 个数据点。*

稳态热–力耦合算例中，铝棒在 `x = 0` 端固定并施加 **300 K**，在 `x = 100 mm` 端保持自由并施加 **400 K**。两端边界均由空间边界目录自动找到。

| 量 | 真机结果 |
| --- | ---: |
| 求解后的温度范围 | 300.000–399.993 K |
| 最大位移幅值 `solid.disp` | 118.139 µm |

按平均升温 50 K 计算，一维轴向自由伸长参考值为 115.000 µm。上表的三维结果为位移幅值。

[原始温度切片](docs/images/coupled_temperature.png) · [原始位移切片](docs/images/coupled_displacement.png) · [算例源码](examples/04_coupled_thermal_expansion_3d.py)

```bash
python examples/04_coupled_thermal_expansion_3d.py --live --output-dir outputs/bench04
```

还可以运行[三维导热](examples/01_heat_conduction_3d.py)、[悬臂梁弯曲](examples/02_cantilever_beam_3d.py)和[平行板静电场](examples/03_parallel_plate_capacitor_3d.py)算例。

## 18 个核心 MCP 工具一览

| 分类 | 工具列表 |
| :--- | :--- |
| **系统体检与模型管理** | `comsol_doctor`, `model_create`, `model_manage`（支持 `open`/`save`/`close`/`list`/`inspect`/`export_script`） |
| **参数与几何** | `param_set`, `geom_add_primitive`, `geom_operation`, `geom_build` |
| **选择集、材料与物理场** | `selection_create`, `material_define`（内置 6 种常见工程材料模板）, `physics_add`, `boundary_add`, `multiphysics_add` |
| **网格、预检与求解** | `mesh_build`, `model_preflight_check`, `study_solve`（支持同步/异步 `job_id`）, `job_status` |
| **后处理与导出** | `field_evaluate`（场统计 + NumPy 最近网格节点探针）, `result_export`（2D 切片 PNG 云图 / CSV 数据） |

## 测试

```bash
# 离线单元测试 + 18 工具端到端 Mock 集成测试（GitHub Actions CI 默认运行）
pytest tests/unit tests/integration_mock -v

# 本机 COMSOL 6.4 真机端到端求解测试（3D 传热、悬臂梁结构静力学、静电场、热-力耦合）
pytest -m live_comsol tests/integration_live -v
```

安装真机依赖后，可运行四类物理场的数值验证矩阵。脚本启动独立的 stdio 服务，在新目录保存解析对照、MCP 调用记录、节点 CSV 和代表性 COMSOL 模型。

```bash
python examples/05_live_verification_matrix.py --output-dir outputs/live-verification
```

矩阵保留悬臂梁粗网格对照，并逐项报告是否达到容差。任一工况超差时，脚本返回非零退出码。可用 `--case` 在新会话中复跑指定工况。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
