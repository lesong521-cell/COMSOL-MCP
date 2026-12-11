# comsol-mcp

在 Codex、Claude Code、Cursor 等 MCP 客户端中建立、求解和查看 **COMSOL Multiphysics** 模型。有 COMSOL 许可证可启用真机后端，也可以先用 Mock 模式离线试跑完整流程。

[![CI on main](https://github.com/lesong521-cell/comsol-mcp/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lesong521-cell/comsol-mcp/actions/workflows/ci.yml) [![COMSOL 6.4 benchmark](https://img.shields.io/badge/COMSOL-6.4%20verified-167a68)](#comsol-64-真机算例) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-316192)](pyproject.toml) [![MIT License](https://img.shields.io/badge/license-MIT-62449c)](LICENSE)

[快速开始](#快速开始) · [真机算例](#comsol-64-真机算例) · [English](README.md)

![COMSOL 6.4 铝棒稳态热膨胀结果，左为温度场，右为位移幅值场](docs/images/comsol-thermal-expansion.png)

*COMSOL 6.4.0.293 真机求解结果。试件尺寸为 100 × 20 × 20 mm，图中在未变形几何上显示温度和位移幅值，每个场均导出了 15,191 个数据点。*

## 快速开始

### 1. 从 GitHub 安装

```bash
git clone https://github.com/lesong521-cell/comsol-mcp.git
cd comsol-mcp
python -m pip install -e .
comsol-mcp doctor --backend mock
python examples/01_heat_conduction_3d.py --backend mock --output-dir outputs/mock-heat
```

Mock 模式无需 COMSOL，输出为合成结果。使用真机后端时，请在已安装并获得授权的 COMSOL 工作站运行 `python -m pip install -e ".[comsol]"` 安装可选依赖，再运行 `comsol-mcp doctor --check-live` 检查环境。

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

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
