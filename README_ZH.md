# `comsol-mcp`

[![CI](https://img.shields.io/badge/CI-Unit%20%26%20Mock%20E2E-blue)](#测试与验证)
[![COMSOL](https://img.shields.io/badge/COMSOL-6.4%20已实测验证-brightgreen)](#comsol-64-兼容性与防幻觉护栏)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

[English](README.md) | [中文文档](README_ZH.md)

**面向 COMSOL Multiphysics 6.0–6.4 的生产级 Model Context Protocol (MCP) 服务器**，专为 OpenAI Codex CLI、Claude Code、Cursor 等 AI 智能体打造。

项目将真实的 `mph` + COMSOL Java API 建模求解能力与**确定性防幻觉护栏**、**COMSOL 6.4 默认 `client-server` 架构**、**无许可证可运行的 Dry-Run / Mock 后端**以及**独立 Python 脚本导出**融为一体。

---

## 为什么选择 `comsol-mcp`？

市面上的 COMSOL MCP 原型在交给 LLM Agent 自主调用时经常失败，原因在于 COMSOL 客户端 Java API 存在大量容易踩坑的隐藏限制。`comsol-mcp` 在协议层直接解决了这些问题：

- **空间边界语义自动测绘（告别 AI 盲猜面编号）**：`geom_build` 自动调用 `geom.measureFinal()` 测绘每个边界面，返回包含 `id`、包围盒、质心、面积/长度以及语义标签（`x_min`、`x_max`、`z_min`、`z_max`、`planar_*`）的边界目录；`selection_create` 立即返回 `matched_entities` 并在命中 0 个实体时主动告警。
- **解决 COMSOL 6.4 `HeatTransfer` 崩溃与热-力耦合难题**：在本地 COMSOL `6.4.0.293` 实测中发现，`mph` 的 `stand-alone` 模式加载传热物理场时会因嵌入式 JVM 内的 ASHRAE SQLite / SLF4J 冲突触发 `FlException: Failed_to_initialize_physics_interface` 崩溃。`comsol-mcp` 默认采用 **`client-server` 模式**（`comsolmphserver`），已在 COMSOL 6.4.0.293 上验证三维传热、悬臂梁结构静力学、静电场和 `ThermalExpansion` 热-力耦合。
- **Java API 防幻觉护栏（Guardrails）**：
  - 自动拦截并纠正/提示常见错误 Tag（例如 `HeatTransferInSolids` -> `HeatTransfer`、`StructuralMechanics` -> `SolidMechanics`、`HeatFlux` -> `BoundaryHeatSource`、`BoxSelection` -> `Box`、`Ball` 选择器 `radius` -> `r`、整型 `entitydim` 自动转字符串）。
  - 强制通过 `mat.propertyGroup("def").set(...)` 写入材料属性。
  - 自动处理 `jpype.JArray(jpype.JInt, 1)` 实体号选择与 `.named(...)` 命名选择。
  - 热膨胀耦合自动走实测可用的 Solid Mechanics `lemm1` 子节点路径，绕开客户端 API 失效的多物理场耦合节点。
  - 静态检查边界表达式中的 `exp()` 下溢风险及客户端 API 失效的 `max()`/`min()`/`if()` 调用。
- **无许可证 Mock / Dry-Run 模式（`--backend mock`）**：无需商业许可证即可完整跑通 18 个 MCP 工具流程、生成逼真 3D 场数据、导出真实 `matplotlib` PNG 切片图与 CSV 数据，支持 GitHub Actions 离线 CI。
- **一键导出可复现 Python 脚本**：建模全过程自动录制，随时通过 `model_manage(action="export_script")` 或 MCP Resource 导出脱离 MCP 独立运行的 `mph` 脚本。
- **双传输协议与企业级安全护栏**：本地 CLI 默认使用 `stdio`；工作站远程仿真支持 `streamable-http`，绑定非回环地址时默认强制 Bearer Token 鉴权（`--auth-token`），并支持 `--workspace-dir` 路径沙箱、Tag 注入防护与节点创建失败自动原子回滚（详见 [SECURITY.md](SECURITY.md)）。

---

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

---

## 18 个核心 MCP 工具一览

| 分类 | 工具列表 |
| :--- | :--- |
| **系统体检与模型管理** | `comsol_doctor`, `model_create`, `model_manage`（支持 `open`/`save`/`close`/`list`/`inspect`/`export_script`） |
| **参数与几何** | `param_set`, `geom_add_primitive`, `geom_operation`, `geom_build` |
| **选择集、材料与物理场** | `selection_create`, `material_define`（内置 6 种常见工程材料模板）, `physics_add`, `boundary_add`, `multiphysics_add` |
| **网格、预检与求解** | `mesh_build`, `model_preflight_check`, `study_solve`（支持同步/异步 `job_id`）, `job_status` |
| **后处理与导出** | `field_evaluate`（场统计 + NumPy 最近网格节点探针）, `result_export`（2D 切片 PNG 云图 / CSV 数据） |

---

## COMSOL 6.4 真机多物理场耦合实测效果图

以下云图由 `examples/04_coupled_thermal_expansion_3d.py --live` 在本地 **COMSOL Multiphysics `6.4.0.293`** 真机直接求解并导出（0.1 m 铝棒，左端 `x_min` 固定 300 K，右端 `x_max` 加热至 400 K，边界面编号全部由空间边界目录自动识别）：

| 温度场切片（`T`：`300.000 K – 399.993 K`） | 热-力耦合位移切片（`solid.disp`：最大 `118.139 um`，一维解析解 `115.000 um`） |
| :---: | :---: |
| ![热-力耦合温度云图](docs/images/coupled_temperature.png) | ![热-力耦合位移云图](docs/images/coupled_displacement.png) |

---

## 测试与物理基准案例

```bash
# 离线单元测试 + 18 工具端到端 Mock 集成测试（GitHub Actions CI 默认运行）
pytest tests/unit tests/integration_mock -v

# 本机 COMSOL 6.4 真机端到端求解测试（3D 传热、悬臂梁结构静力学、静电场、热-力耦合）
pytest -m live_comsol tests/integration_live -v

# 运行带理论解校核的多物理场示例（支持 --backend mock 快速预演或 --live 真机求解）
python examples/04_coupled_thermal_expansion_3d.py --live --output-dir outputs/bench04
```

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源。
