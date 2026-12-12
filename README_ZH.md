# comsol-mcp

在 Codex、Claude Code、Claude Desktop、Cursor 等 MCP 客户端中建立、求解和查看 **COMSOL Multiphysics** 模型。有 COMSOL 许可证可启用真机后端，也可以先用 Mock 模式零许可证离线试跑全套 18 个工具。

[![PyPI](https://img.shields.io/pypi/v/comsol-mcp.svg)](https://pypi.org/project/comsol-mcp/) [![CI on main](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml) [![COMSOL 6.4 benchmark](https://img.shields.io/badge/COMSOL-6.4%20verified-167a68)](#comsol-64-真机算例) [![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-316192)](pyproject.toml) [![MIT License](https://img.shields.io/badge/license-MIT-62449c)](LICENSE)

[快速开始](#快速开始) · [真机验证结果](#真机验证结果) · [版本兼容与社区](#comsol-版本兼容性与社区) · [发行版](https://github.com/lesong521-cell/COMSOL-MCP/releases) · [English](README.md)

**MCP 平台收录**　[官方 MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.lesong521-cell%2Fcomsol-mcp/versions/latest) · [Glama](https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp) · [getmcpindex](https://getmcpindex.com/s/io-github-lesong521-cell-comsol-mcp) · [MCP Radar](https://mcp.liqiwa.com/s/lesong521-cell--COMSOL-MCP.html)

[mcpcost 的独立 stdio 探测](https://mcpcost.ulehla.dev/s/io.github.lesong521-cell/comsol-mcp)在 PyPI v0.4.0 中发现了 18 个工具。

![焦耳热实测。左图为 2 V 棒体温度示意，右图比较不同电压下的 COMSOL 节点值与解析解](docs/images/joule-heating.svg)

电压从 **1 V 增至 2 V**，这根恒电导率棒的峰值温升从 **12.5 K 增至 50.0 K**。右图圆点来自 COMSOL 6.4.0.293 的节点导出，实线为解析解。左图网格为示意。

[电热与非等温流实测](docs/verification/multiphysics.md#中文说明) · [Python / MCP 算例](examples/08_joule_heating.py) · [独立 Java 算例](examples/java/README.md#中文说明)

<details>
<summary>查看免许可证的 Mock 演示</summary>

![三维稳态导热的 Mock 动态演示，包括连接 MCP、选择边界、求解前预检和导出温度场](docs/images/mock-mcp-demo.gif)

*独立 Python 客户端通过 stdio 调用 MCP 服务。Mock 模式无需安装 COMSOL，演示中的场值为合成结果。*

</details>

## 真机验证结果

当前源码版在 Windows 上通过 **10 项真机回归测试**。另见[电热与流热验证](docs/verification/multiphysics.md#中文说明)和[多研究取值及导出验证](docs/verification/field-results.md#中文说明)。

在[硅片分割端面导热算例](docs/verification/field-results.md#中文说明)中，补全边界选择后，**24,673 个导出节点**与解析解的温差均在 **0.001 K** 以内。页面提供修正前后的节点 CSV。

在 Windows 与 COMSOL 6.4.0.293 环境中，独立 MCP 客户端完成了稳态导热、静电、悬臂梁弯曲和热力耦合 **4 组共 16 个工况**，其中 **15 个达到设定容差**。

- 悬臂梁粗网格的梁端位移误差为 **3.44%**，超过 3% 容差。加密到 421 个单元后，误差降至 **0.67%**。
- 两端温差为 100 K 时，铝棒自由端平均轴向位移为 **115.069 µm**，一维参考值为 **115.000 µm**。两个独立 stdio 进程与一个本机 HTTP 进程导出的节点 CSV 完全一致。
- 同一模型先做稳态求解，再扫频 10 Hz 和 20 Hz。回归测试区分了这三组结果，并核对了指定频点的 CSV 导出和模型重开后的取值。

[实验方法与结果图](docs/verification/comsol-64-windows.md#中文说明) · [16 个工况汇总 CSV](docs/verification/cases.csv) · [复现脚本](examples/05_live_verification_matrix.py)

## 快速开始

### 1. 安装并检查命令行

多研究和数据集选择、频域研究修复、COMSOL 版本选择均在 v0.4.0 之后加入。使用这些功能时，请按 [`main` 分支的源码安装步骤](#comsol-版本兼容性与社区)操作。

可直接通过 `uvx` 零安装体验离线 Mock 模式，或从 [PyPI](https://pypi.org/project/comsol-mcp/) 安装：

```bash
# 零安装直接体验离线 Mock 模式
uvx comsol-mcp serve --backend mock

# 或通过 pip 安装（离线 Mock 模式）
python -m pip install comsol-mcp
comsol-mcp doctor --backend mock

# 在已有 COMSOL 许可证的工作站上安装真机依赖（mph + jpype1）
python -m pip install "comsol-mcp[comsol]"
comsol-mcp doctor --check-live

# 零许可证离线解析任意 .mph 归档信息（版本、参数、物理场与 SHA-256）
comsol-mcp inspect path/to/model.mph

# 或通过 GitHub Packages 运行免 Python 环境的 Docker Mock 容器
docker run -i --rm ghcr.io/lesong521-cell/comsol-mcp:latest
```

<details>
<summary>其他安装方式：GitHub Releases Wheel 或源码安装</summary>

```bash
# 从 GitHub Release Wheel 安装
python -m pip install https://github.com/lesong521-cell/COMSOL-MCP/releases/download/v0.4.0/comsol_mcp-0.4.0-py3-none-any.whl

# 从源码安装并运行上方动态演示
git clone https://github.com/lesong521-cell/COMSOL-MCP.git comsol-mcp
cd comsol-mcp
python -m pip install -e ".[dev]"
python examples/00_mock_mcp_demo.py
```

演示将温度场 PNG、节点 CSV 和 `mph` Python 脚本写入 `outputs/mock-demo/`。

</details>

### 2. 接入常见 MCP 客户端

#### OpenAI Codex CLI

```bash
# 离线 Mock 模式
codex mcp add comsol-mock -- uvx comsol-mcp serve --backend mock

# 真机 COMSOL 工作站模式
codex mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

或在 `~/.codex/config.toml` 中写入（详见 [integrations/codex/config.toml.example](integrations/codex/config.toml.example)）：

```toml
[mcp_servers.comsol]
command = "comsol-mcp"
args = ["serve", "--session", "client-server", "--cores", "4"]
```

建议同时把 [integrations/codex/SKILL.md](integrations/codex/SKILL.md) 放入 `~/.codex/skills/`，引导 Codex 按「体检 → 建模 → 求解前预检 → 求解 → 后处理」的稳健顺序工作。

#### Claude Code

```bash
# 离线 Mock 模式
claude mcp add comsol-mock -- uvx comsol-mcp serve --backend mock

# 真机 COMSOL 工作站模式
claude mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

更多说明见 [integrations/claude-code/README.md](integrations/claude-code/README.md)。

<details>
<summary>Claude Desktop 配置（<code>claude_desktop_config.json</code>）</summary>

可直接使用 [integrations/claude-desktop/claude_desktop_config.json](integrations/claude-desktop/claude_desktop_config.json)：

```json
{
  "mcpServers": {
    "comsol-mock": {
      "command": "uvx",
      "args": ["comsol-mcp", "serve", "--backend", "mock"]
    },
    "comsol": {
      "command": "comsol-mcp",
      "args": ["serve", "--session", "client-server", "--cores", "4"]
    }
  }
}
```

</details>

<details>
<summary>Cursor / Cline / Cherry Studio 配置（<code>mcp.json</code>）</summary>

将 [integrations/cursor/mcp.json](integrations/cursor/mcp.json) 放入 `.cursor/mcp.json` 或 `~/.cursor/mcp.json`：

```json
{
  "mcpServers": {
    "comsol-mock": {
      "command": "uvx",
      "args": ["comsol-mcp", "serve", "--backend", "mock"]
    },
    "comsol": {
      "command": "comsol-mcp",
      "args": ["serve", "--session", "client-server", "--cores", "4"]
    }
  }
}
```

</details>

<details>
<summary>OpenCode 配置（<code>opencode.json</code>）</summary>

将 [integrations/opencode/opencode.json](integrations/opencode/opencode.json) 放入项目根目录：

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "comsol-mock": {
      "type": "local",
      "command": ["uvx", "comsol-mcp", "serve", "--backend", "mock"],
      "enabled": true
    }
  }
}
```

</details>

### 3. 首句试跑提示词

连接 `comsol-mock` 或真机 `comsol` 后，可以直接把下面任意一句发给 AI：

- **从零建立热力耦合算例并出图**：
  > 在 COMSOL 中建立一个 100 × 20 × 20 mm 铝棒，固定 `x_min` 面并设为 300 K，在 `x_max` 面施加 400 K，添加热膨胀多物理场耦合，做求解前预检后求解，最后导出温度/位移切片 PNG 和可独立复现的 `mph` Python 脚本。
- **接管已有 `.mph` 模型做参数化扫描**：
  > 打开我现有的 COMSOL 模型，把 `T_hot` 参数依次扫描 `350, 400, 450, 500 K`，并汇总每组温度的最小值、最大值和平均值。

### 4. 实时共享 COMSOL Desktop 桌面界面（`--comsol-port`）

希望在 AI 建模和求解的同时，在本地 COMSOL Desktop 窗口里实时看到模型树和几何变化？可先启动 COMSOL Server，再用 COMSOL Desktop 以客户端模式连接同一端口（`文件 -> 客户端-服务器 -> 连接到服务器`），最后让 `comsol-mcp` 附着到该端口：

```bash
comsol mphserver -port 2036
comsol-mcp serve --comsol-port 2036 --cores 4
```

### 5. 远程工作站模式（带 Bearer 鉴权与工作区沙箱的 `streamable-http`）

在安装有 COMSOL 的工作站上启动：

```bash
export COMSOL_MCP_AUTH_TOKEN="replace-with-strong-secret"
comsol-mcp serve --transport streamable-http --host 127.0.0.1 --port 8000 --cores 8 \
  --workspace-dir /path/to/simulations
```

远程连接时，使用 HTTPS 反向代理或 SSH 隧道传输令牌。每个服务进程适用于一个信任域，持有共享令牌的客户端可以访问该进程中的模型和任务。详见[安全说明](SECURITY.md)。

## 适合用来做什么

- **施加边界条件前先查找几何面。** 空间边界目录返回面编号、包围盒、质心和 `x_min` 等位置标签。创建命名选择集后，可查看实际匹配数量。
- **按 COMSOL 6.4 已验证的方式建模和求解。** 默认使用 `client-server` 运行传热，处理已验证的 Java 标签与 JPype 类型。请在 `study_solve` 前单独调用 `model_preflight_check`。
- **确认读到的是哪次求解。** 用 `model_manage(action="inspect")` 查看解数据集。取值与导出时使用同一个 `dataset_tag` 和从 1 开始的 `solution_index`。[调用示例与适用范围](docs/verification/field-results.md#中文说明)
- **接管现有模型扫参，并复现分享结果。** 支持打开已有 `.mph` 文件做参数化扫描，覆盖保存时自动生成 `.bak-*` 时间戳备份，为预检、场评估与导出文件附带 SHA-256 溯源指纹，并可导出可独立运行的 `mph` Python 脚本、节点 CSV 和 PNG 场切片。

<a name="支持的多物理场场景示例"></a>

## 多物理场概念图

![多物理场可视化示意：硅芯片 TSV 导热、微电极静电场、微通道层流与压力声学谐振腔](docs/images/multiphysics-showcase.png)

![三维热场与有限元结构模态变形可视化示意](docs/images/multiphysics-3d-modes.png)

*以上为 `comsol-mcp` 覆盖的典型多物理场建模场景示意（由 Python/SciPy 数值求解绘制，涵盖传热、静电、层流、压力声学与结构力学等领域）。COMSOL 6.4.0.293 真机实测导出的云图与 16 工况误差基准见下方 [COMSOL 6.4 真机算例](#comsol-64-真机算例) 与 [实验方法与结果图](docs/verification/comsol-64-windows.md#中文说明)。*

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

更多可直接运行的示例脚本：
- [三维导热](examples/01_heat_conduction_3d.py)
- [悬臂梁弯曲](examples/02_cantilever_beam_3d.py)
- [平行板静电场](examples/03_parallel_plate_capacitor_3d.py)
- [已有模型参数化扫描（输出汇总 CSV 与对比曲线图）](examples/06_parametric_sweep.py)
- [带圆柱分区的均匀硅片导热对照](examples/07_chip_tsv_thermal.py) · [修复前后节点数据](docs/verification/field-results.md#split-chip-faces)

## 18 个核心 MCP 工具一览

| 分类 | 工具列表 |
| :--- | :--- |
| **系统体检与模型管理** | `comsol_doctor`, `model_create`, `model_manage`（支持 `open`/`save`/`close`/`list`/`inspect`/`inspect_file`/`export_script`/`export_java`） |
| **参数与几何** | `param_set`, `geom_add_primitive`, `geom_operation`, `geom_build` |
| **选择集、材料与物理场** | `selection_create`, `material_define`（内置 12 种常见工程材料模板）, `physics_add`, `boundary_add`, `multiphysics_add` |
| **网格、预检与求解** | `mesh_build`, `model_preflight_check`, `study_solve`（支持同步/异步 `job_id`）, `job_status` |
| **后处理与导出** | `field_evaluate`（节点统计与最近节点探针）、`result_export`（PNG 切片或 CSV）。两者均支持指定数据集和内层解序号 |

### MCP Resources & Prompts
- `comsol://api/capabilities` — 可选版本、各耦合所需物理场、绑定参数及实测范围。
- `comsol://api/verified-tags/6.4` — 旧版 API 标签注册表，附各接口版本备注。
- `comsol://guides/live-gui-session` — 共享实时 COMSOL Desktop GUI 会话操作指南（`--comsol-port`）。
- `comsol://knowledge/physics-guides` — 内置物理场快速配置指南（传热、力学、热膨胀、静电、层流、声学、PDE）。
- `comsol://knowledge/troubleshooting` — COMSOL 6.4 / MPh / JPype 高频报错与解决方案库。
- `comsol://knowledge/best-practices` — 校验优先的仿真工程规范清单。
- `comsol://model/{model_id}/tree` — 实时结构化模型树 JSON。
- `comsol://model/{model_id}/script` — 实时可独立运行的 `mph` Python 脚本。
- `guided_simulation_workflow` / `troubleshoot_comsol_issue` — 仿真引导与故障排查提示词模板。

## COMSOL 版本兼容性与社区

在源码版中，`doctor`、`serve` 和验证脚本可选 `6.1`、`6.2`、`6.3`、`6.4` 或 `auto`。可通过环境变量 `COMSOL_MCP_COMSOL_VERSION` 设定默认值。命令行优先。切换版本要启动新进程。未安装指定版本或运行时版本不符时会报错。

| 版本或场景 | 已核实范围 |
| --- | --- |
| 6.1、6.2、6.3 | 启动参数、错版拦截与 Mock 流程通过离线测试。尚无对应真机求解记录 |
| 6.4.0.293 Windows | 已做导热、静电、固体、热膨胀、电热及非等温流实测。各算例判据见验证页 |
| 声固耦合 | 已查验节点与接口绑定。单一实体上选区为空，未验证声固求解 |

从源码仓库根目录运行以下命令。已发布的 0.4.0 不包含本次新增功能。

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
comsol-mcp serve --comsol-version 6.4 --session client-server
```

将 `6.4` 换成安装版本即可。`auto` 使用 MPh 的自动发现。先核对许可模块，再用新目录验证。旧版模型请另存副本，避免覆盖后无法用原版本打开。`model_manage(action="export_java", model_id=..., path="Bar2V.java")` 可从真机导出原生 Java 源文件。分享前检查本地路径和历史操作。

[完整复现步骤及能力边界](docs/verification/multiphysics.md#中文说明) · [同类项目调研](docs/research/comsol-projects.zh.md)

- [v0.3.0 PyPI 发布公告与真机验证摘要](https://github.com/lesong521-cell/COMSOL-MCP/discussions/1)
- [COMSOL 6.0–6.4 版本兼容打卡与路线图投票](https://github.com/lesong521-cell/COMSOL-MCP/discussions/2)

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

## 学术引用与开源协议

<img src="docs/images/canva-joule.png" align="right" width="180" alt="项目电热概念插画，由 Canva 生成">

如果本项目对你的科研或工程有帮助，可使用 GitHub 页面右侧的 **Cite this repository** 引用（基于 [CITATION.cff](CITATION.cff)）。

本项目基于 [MIT License](LICENSE) 开源。
