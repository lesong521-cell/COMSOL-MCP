<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-banner-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/hero-banner-light.svg">
  <img alt="comsol-mcp — 校验优先的 COMSOL Multiphysics MCP 服务" src="docs/images/hero-banner-dark.svg" width="100%">
</picture>

<p>
  <strong>在 Codex、Claude Code、Claude Desktop、Cursor、OpenCode 等 MCP 客户端中构建、校验、求解并导出可复现的 COMSOL Multiphysics® 模型。</strong><br>
  无许可证可在 Mock 模式下零门槛试跑全套 18 个工具；接入工作站即可开启 COMSOL 真机求解与桌面实时联动。
</p>

[![PyPI](https://img.shields.io/pypi/v/comsol-mcp.svg?style=flat-square)](https://pypi.org/project/comsol-mcp/)
[![Glama MCP Server](https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp/badges/score.svg)](https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp)
[![CI on main](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml)
[![COMSOL 6.4 benchmark](https://img.shields.io/badge/COMSOL-6.4%20verified-167a68?style=flat-square)](#comsol-64-真机算例)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-316192?style=flat-square)](pyproject.toml)
[![MIT License](https://img.shields.io/badge/license-MIT-62449c?style=flat-square)](LICENSE)

<p>
  <a href="#快速开始">快速开始</a> ·
  <a href="#真机验证结果">真机验证结果</a> ·
  <a href="#18-个核心-mcp-工具一览">工具与资源</a> ·
  <a href="#comsol-版本兼容性与社区">版本兼容与社区</a> ·
  <a href="https://github.com/lesong521-cell/COMSOL-MCP/releases">发行版</a> ·
  <a href="README.md">English</a>
</p>

<p>
  <strong>MCP 平台收录</strong>
  <a href="https://registry.modelcontextprotocol.io/v0.1/servers/io.github.lesong521-cell%2Fcomsol-mcp/versions/latest">官方 MCP Registry</a> ·
  <a href="https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp">Glama</a> ·
  <a href="https://getmcpindex.com/s/io-github-lesong521-cell-comsol-mcp">getmcpindex</a> ·
  <a href="https://mcp.liqiwa.com/s/lesong521-cell--COMSOL-MCP.html">MCP Radar</a>
  <br>
  <sub><a href="https://mcpcost.ulehla.dev/s/io.github.lesong521-cell/comsol-mcp">mcpcost 独立 stdio 探测</a>已在 PyPI v0.4.0 中验证全部 18 个工具。</sub>
</p>

</div>

---

<div align="center">

![焦耳热实测：左图为 2 V 棒体温度示意，右图比较不同电压下的 COMSOL 节点值与解析解](docs/images/joule-heating.svg)

<p>
  偏压从 <strong>1 V 增至 2 V</strong> 时，恒电导率导体的峰值温升从 <strong>12.5 K 增至 50.0 K</strong>（四倍关系）。<br>
  <sub>右图圆点来自 COMSOL 6.4.0.293 导出节点，实线为解析解；左侧网格为几何示意。</sub><br>
  <a href="docs/verification/multiphysics.md#中文说明">电热与非等温流实测</a> ·
  <a href="examples/08_joule_heating.py">Python / MCP 算例</a> ·
  <a href="examples/java/README.md#中文说明">独立 Java 算例</a>
</p>

</div>

<details>
<summary>查看免许可证的 Mock 动态演示（无需安装 COMSOL）</summary>

<div align="center">

![三维稳态导热的 Mock 动态演示，包括连接 MCP、选择边界、求解前预检和导出温度场](docs/images/mock-mcp-demo.gif)

*独立 Python 客户端通过 `stdio` 调用 MCP 服务。Mock 模式无需安装 COMSOL，演示中的场值为合成结果。*

</div>

</details>

## 为什么选择 `comsol-mcp`？

<table>
<tr>
<td width="50%" valign="top">

### 零许可证试跑 &amp; 离线 `.mph` 体检
- 通过 `uvx` 或 GHCR Docker 容器直接体验全套 18 个 MCP 工具，无需本地 COMSOL 许可证。
- 零许可证离线解析任意 `.mph` 归档（`comsol-mcp inspect model.mph`），秒级读取版本、参数、物理场标签与 SHA-256，无需启动 JVM。

</td>
<td width="50%" valign="top">

### 校验优先的工程防错护栏
- **空间边界目录**自动标定几何面 `x_min`–`z_max` 包围盒与质心——硅片分割端面纠错后，24,673 个节点最大误差从 `0.01476 K` 降至 **`0.000005 K`**。
- 显式 `dataset_tag` + `solution_index` 杜绝读串旧研究解；默认 `client-server` 规避 COMSOL 6.4 传热内嵌 JVM 崩溃。

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 可独立复现 Python &amp; Java 双导出
- 支持导出 JPype 类型安全的独立 `mph` Python 脚本（`export_script`）及原生 COMSOL `.java` 源码（`export_java`）。
- 覆盖保存自动生成 `.bak-*` 时间戳备份，并为导出文件与评估结果附带 SHA-256 溯源指纹。

</td>
<td width="50%" valign="top">

### 桌面端实时联动 &amp; 远程安全托管
- 通过 `--comsol-port 2036` 附着到本地 `comsol mphserver`，在 COMSOL Desktop 窗口里实时看着 AI 建树、加边界与求解。
- 远程工作站支持带恒定时间 Bearer 鉴权与 `--workspace-dir` 路径沙箱的 `streamable-http` 模式。

</td>
</tr>
</table>

### 系统架构与工作流

```mermaid
flowchart LR
    subgraph Clients["MCP 客户端"]
        C1["Codex CLI"]
        C2["Claude Code 与 Desktop"]
        C3["Cursor 与 OpenCode"]
    end

    subgraph Server["comsol-mcp 服务端 (stdio / streamable-http)"]
        T["18 工具与 8 资源"]
        G["COMSOL 6.1-6.4 护栏"]
        S["空间边界目录"]
        P["求解前预检与选解隔离"]
        T --> G --> S --> P
    end

    subgraph Backends["执行后端"]
        M["Mock 后端 (零许可证离线)"]
        L["真机 COMSOL 6.1-6.4 (client-server / 桌面联动)"]
    end

    subgraph Outputs["可复现工程产物"]
        O1["mph Python 与原生 .java"]
        O2["节点 CSV 与 PNG 云图"]
        O3["SHA-256 指纹与 .bak 备份"]
    end

    Clients --> Server
    P --> M
    P --> L
    M --> Outputs
    L --> Outputs
```

## 真机验证结果

以下实测均在 **Windows + COMSOL 6.4.0.293**（`client-server` 模式）上完成，并配合 **147 项离线单元测试与 Mock 集成测试**持续回归。

| 验证项目 | 覆盖范围 | 真机实测结果（COMSOL 6.4.0.293） | 原始数据与方法 |
| :--- | :--- | :--- | :--- |
| **四物理场解析验证矩阵** | 16 个工况（导热、静电、悬臂梁弯曲、热力耦合） | **15 / 16** 达到容差；铝棒自由端轴向位移 **115.069 µm**（1D 解析参考 **115.000 µm**）；2 次 `stdio` + 1 次 HTTP 导出 CSV 逐字节一致 | [实验方法](docs/verification/comsol-64-windows.md#中文说明) · [CSV](docs/verification/cases.csv) |
| **三电压焦耳热耦合** | `0 V`、`1 V`、`2 V`（电流 + 固体传热） | 峰值温升呈四倍关系 **12.5 K → 50.0 K**；2 V 全场 15,191 个节点最大温差 **0.0000917 K**、最大电势差 **0.24 µV**（`usestol=on`, `stol=1e-6`） | [电热报告](docs/verification/multiphysics.md#中文说明) · [CSV](docs/verification/joule.csv) |
| **独立 Java 批处理复算** | `JouleHeating.java`（`comsolcompile` + `comsolbatch`） | 中心温升 **49.966 K**（误差 `0.067%`），体积分总功率 **15.998 W**；禁用耦合负对照降至 `-0.000438 K` 并按预期失败 | [Java 说明](examples/java/README.md#中文说明) |
| **硅片分割端面导热纠错** | `60 × 60 × 5 µm` 含圆柱分区硅片 | 补全圆形分区选择集后，全部 **24,673 个节点**误差从 `0.01476 K` 降至 **`0.000005 K`**（超 0.001 K 点数为 `0`） | [节点对比](docs/verification/field-results.md#中文说明) |
| **多研究选解与频点隔离** | 稳态（`dset1`）+ 扫频（`dset2`: 10 &amp; 20 Hz） | 准确区分稳态（`5.063538 µm`）、10 Hz（`5.063729 µm`）与 20 Hz（`5.064302 µm`）；CSV 峰值误差 `&lt; 1e-7`，重开模型可恢复稳态解 | [多研究说明](docs/verification/field-results.md#中文说明) |
| **非等温流对流冷却** | `LaminarFlow` + `HeatTransferInFluids`（`0` vs `1 µm/s`） | 距几何中心 0.81 mm 探针节点从静止时的 `305.034 K` 降至 `1 µm/s` 时的 `304.429 K`（峰值流速 `1.658 µm/s`） | [流热记录](docs/verification/multiphysics.md#中文说明) |
| **自动化回归测试集** | GitHub CI + 本机 COMSOL 工作站 | **147 项**离线单测 / Mock 端到端测试 + **10 项** COMSOL 6.4 真机回归测试全部通过 | [测试命令](#测试) |

> [!NOTE]
> **透明边界与实测说明：** 在 16 工况矩阵中，刻意保留的 36 单元粗网格悬臂梁误差为 `3.44%`（超过 3% 容差），加密至 421 个单元后降至 `0.67%`。真机数值验证目前仅覆盖 **COMSOL 6.4.0.293 (Windows)**；`6.1`–`6.3` 仅完成离线选版参数、错版拦截与 Mock 流程测试。声固耦合目前仅完成节点创建与接口绑定核验（单一实体选区为空，尚未声称声固求解结果）。

## 快速开始

### 1. 安装并检查命令行

**v0.5.0** 已正式支持 `6.1`–`6.4` 版本选择、多研究 `dataset_tag` + `solution_index` 选解、频域步映射修复以及原生 `export_java`。可通过 `uvx` 零安装体验，或从 [PyPI](https://pypi.org/project/comsol-mcp/) 安装/升级：

```bash
# 零安装直接体验离线 Mock 模式
uvx comsol-mcp serve --backend mock

# 或通过 pip 安装 / 升级（离线 Mock 模式）
python -m pip install -U comsol-mcp
comsol-mcp doctor --backend mock

# 在已有 COMSOL 许可证的工作站上安装真机依赖（mph + jpype1）
python -m pip install -U "comsol-mcp[comsol]"
comsol-mcp doctor --check-live

# 零许可证离线解析任意 .mph 归档信息（版本、参数、物理场与 SHA-256）
comsol-mcp inspect path/to/model.mph

# 或通过 GitHub Packages 运行免 Python 环境的 Docker Mock 容器
docker run -i --rm ghcr.io/lesong521-cell/comsol-mcp:latest
```

<details>
<summary>其他安装方式：GitHub Releases Wheel 或源码安装</summary>

可从 [GitHub 最新发布页](https://github.com/lesong521-cell/COMSOL-MCP/releases/latest) 下载 `.whl` 文件，或直接安装 v0.5.0 Wheel / 从源码运行：

```bash
# 从 GitHub Release Wheel 安装（或替换为本地下载的 .whl 路径）
python -m pip install https://github.com/lesong521-cell/COMSOL-MCP/releases/download/v0.5.0/comsol_mcp-0.5.0-py3-none-any.whl

# 从源码安装并运行动态演示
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

- **从零建立热–力耦合算例并出图**：
  > 在 COMSOL 中建立一个 100 × 20 × 20 mm 铝棒，固定 `x_min` 面并设为 300 K，在 `x_max` 面施加 400 K，添加热膨胀多物理场耦合，做求解前预检后求解，最后导出温度/位移切片 PNG 和可独立复现的 `mph` Python 脚本。
- **焦耳热耦合求解与原生 Java 导出**：
  > 建立一个 100 × 20 × 20 mm 导体棒（`σ = 1000 S/m`, `k = 10 W/(m·K)`），两端保持 300 K，在 `x_min` 加 0 V、`x_max` 加 2 V，添加焦耳热耦合求解，报告峰值温升并通过 `export_java` 导出原生 Java 源码。
- **检查多研究 `.mph` 并做参数化扫描**：
  > 打开我现有的 COMSOL 模型，先检查 `data.tree.solution_datasets` 确认各研究对应的解数据集，再把 `T_hot` 扫描 `350, 400, 450, 500 K`，汇总每组温度的最小值、最大值和平均值。

> [!TIP]
> 请在 `study_solve` 前显式调用 `model_preflight_check`。遇到多研究或重开模型时，先运行 `model_manage(action="inspect")` 核对 `dataset_tag`，并在 `field_evaluate` 与 `result_export` 中传入同一个 `dataset_tag` 和从 1 开始的 `solution_index`。详见[调用示例与适用范围](docs/verification/field-results.md#中文说明)。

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

远程连接时，请通过 HTTPS 反向代理或 SSH 隧道传输令牌。每个服务进程对应一个信任域，持有共享令牌的客户端可访问该进程内的模型与任务。详见[安全说明](SECURITY.md)。

## COMSOL 6.4 真机算例

<div align="center">

![COMSOL 6.4 铝棒稳态热膨胀结果，左为温度场，右为位移幅值场](docs/images/comsol-thermal-expansion.png)

*COMSOL 6.4.0.293 真机求解结果。试件尺寸为 100 × 20 × 20 mm，图中在未变形几何上显示温度和位移幅值，每个场均导出了 15,191 个数据点。*

</div>

稳态热–力耦合算例中，铝棒在 `x = 0` 端固定并施加 **300 K**，在 `x = 100 mm` 端保持自由并施加 **400 K**。两端边界均由空间边界目录自动找到。

| 量 | 真机结果 |
| --- | ---: |
| 求解后的温度范围 | `300.000–399.993 K` |
| 自由端平均轴向位移（`u`） | `115.069 µm`（一维解析参考 `115.000 µm`） |
| 最大位移幅值 `solid.disp` | `118.139 µm` |

[原始温度切片](docs/images/coupled_temperature.png) · [原始位移切片](docs/images/coupled_displacement.png) · [算例源码](examples/04_coupled_thermal_expansion_3d.py)

```bash
python examples/04_coupled_thermal_expansion_3d.py --live --output-dir outputs/bench04
```

### 可直接运行的示例脚本

| 编号 | 算例说明 | 支持模式 | 源码 |
| :--- | :--- | :--- | :--- |
| **00** | 离线 `stdio` 导热动画演示 | Mock | [00_mock_mcp_demo.py](examples/00_mock_mcp_demo.py) |
| **01** | 三维稳态导热 | Mock &amp; 真机 6.4 | [01_heat_conduction_3d.py](examples/01_heat_conduction_3d.py) |
| **02** | 悬臂梁弯曲（含网格收敛对照） | Mock &amp; 真机 6.4 | [02_cantilever_beam_3d.py](examples/02_cantilever_beam_3d.py) |
| **03** | 平行板静电场 | Mock &amp; 真机 6.4 | [03_parallel_plate_capacitor_3d.py](examples/03_parallel_plate_capacitor_3d.py) |
| **04** | 铝棒稳态热–力耦合膨胀 | Mock &amp; 真机 6.4 | [04_coupled_thermal_expansion_3d.py](examples/04_coupled_thermal_expansion_3d.py) |
| **05** | 四物理场 16 工况数值验证矩阵 | 真机 6.4 | [05_live_verification_matrix.py](examples/05_live_verification_matrix.py) |
| **06** | 已有模型参数化扫描（汇总 CSV + 曲线图） | Mock &amp; 真机 6.4 | [06_parametric_sweep.py](examples/06_parametric_sweep.py) |
| **07** | 带圆柱分区的均匀硅片导热对照 | Mock &amp; 真机 6.4 | [07_chip_tsv_thermal.py](examples/07_chip_tsv_thermal.py) · [节点数据](docs/verification/field-results.md#split-chip-faces) |
| **08** | 三电压焦耳热（`0 / 1 / 2 V`）+ SVG 报告 | Mock &amp; 真机 6.4 | [08_joule_heating.py](examples/08_joule_heating.py) |
| **Java** | 无 Python 的独立 COMSOL Java 批处理复核 | 真机 6.4 | [examples/java/README.md](examples/java/README.md#中文说明) |

## 18 个核心 MCP 工具一览

| 分类 | 工具列表 |
| :--- | :--- |
| **系统体检与模型管理** | `comsol_doctor`, `model_create`, `model_manage`（支持 `open`/`save`/`close`/`list`/`inspect`/`inspect_file`/`export_script`/`export_java`） |
| **参数与几何** | `param_set`, `geom_add_primitive`, `geom_operation`, `geom_build` |
| **选择集、材料与物理场** | `selection_create`, `material_define`（内置 12 种工程材料模板）, `physics_add`, `boundary_add`, `multiphysics_add` |
| **网格、预检与求解** | `mesh_build`, `model_preflight_check`, `study_solve`（支持同步/异步 `job_id`）, `job_status` |
| **后处理与导出** | `field_evaluate`（节点统计与最近节点探针）、`result_export`（PNG 切片或 CSV）— 均支持 `dataset_tag` 与从 1 开始的 `solution_index` |

### MCP Resources &amp; Prompts

| 类型 | URI / 名称 | 说明 |
| :--- | :--- | :--- |
| Resource | `comsol://api/capabilities` | 可选版本、各耦合所需物理场、绑定参数与实测覆盖范围 |
| Resource | `comsol://api/verified-tags/6.4` | 旧版 API 标签注册表，附版本备注 |
| Resource | `comsol://guides/live-gui-session` | 共享实时 COMSOL Desktop GUI 会话操作指南（`--comsol-port`） |
| Resource | `comsol://knowledge/physics-guides` | 内置物理场快速配置指南（传热、力学、热膨胀、静电、层流、声学、PDE） |
| Resource | `comsol://knowledge/troubleshooting` | COMSOL 6.4 / MPh / JPype 高频报错与精准排查库 |
| Resource | `comsol://knowledge/best-practices` | 校验优先的仿真工程规范清单 |
| Resource | `comsol://model/{model_id}/tree` | 实时结构化模型树 JSON |
| Resource | `comsol://model/{model_id}/script` | 实时可独立运行的 `mph` Python 脚本 |
| Prompt | `guided_simulation_workflow` / `troubleshoot_comsol_issue` | 仿真引导与故障排查提示词模板 |

## COMSOL 版本兼容性与社区

`doctor`、`serve` 与验证脚本支持 `--comsol-version`（可选 `6.1`、`6.2`、`6.3`、`6.4` 或 `auto`，优先级高于环境变量 `COMSOL_MCP_COMSOL_VERSION`）。切换版本需启动新进程；未安装指定版本或运行时版本不匹配时会立即报错拦截。

| 版本或场景 | 已核实范围 |
| --- | --- |
| `6.1`、`6.2`、`6.3` | 启动参数、错版拦截与 Mock 流程通过离线测试；尚无对应真机求解记录，欢迎社区打卡 |
| `6.4.0.293` (Windows) | 已实测导热、静电、固体力学、热膨胀、电热耦合、硅片分区导热与非等温流 |
| 声固耦合 | 已查验节点与接口绑定；单一实体上选区为空，尚未声称声固求解结果 |

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
comsol-mcp serve --comsol-version 6.4 --session client-server
```

将 `6.4` 换成你的实际版本，或设为 `auto` 使用 MPh 自动发现。运行前请先核对许可模块，旧版模型请另存副本以免覆盖升级格式。可用 `model_manage(action="export_java", model_id=..., path="Bar2V.java")` 从真机导出原生 Java 源文件（对外分享前请检查本地路径与历史操作）。

<a name="支持的多物理场场景示例"></a>

<details>
<summary>多物理场概念图（Python / SciPy 绘制的覆盖场景示意）</summary>

![多物理场可视化示意：硅芯片 TSV 导热、微电极静电场、微通道层流与压力声学谐振腔](docs/images/multiphysics-showcase.png)

![三维热场与有限元结构模态变形可视化示意](docs/images/multiphysics-3d-modes.png)

*以上为 `comsol-mcp` 覆盖的典型多物理场建模场景示意（由 Python/SciPy 数值求解绘制，涵盖传热、静电、层流、压力声学与结构力学等领域）。COMSOL 6.4.0.293 真机实测导出的云图与误差基准见上方[真机验证结果](#真机验证结果)。*

</details>

[完整复现步骤及能力边界](docs/verification/multiphysics.md#中文说明) · [同类项目调研](docs/research/comsol-projects.zh.md) · [v0.3.0 发布公告与验证摘要](https://github.com/lesong521-cell/COMSOL-MCP/discussions/1) · [COMSOL 6.0–6.4 兼容打卡与路线图投票](https://github.com/lesong521-cell/COMSOL-MCP/discussions/2)

## 测试

```bash
# 离线单元测试 + 18 工具端到端 Mock 集成测试（GitHub Actions CI 默认运行）
pytest tests/unit tests/integration_mock -v

# 本机 COMSOL 6.4 真机端到端求解测试（传热、固体、静电、热力耦合、非等温流、多研究选解）
pytest -m live_comsol tests/integration_live -v

# 四物理场数值验证矩阵（在新目录保存解析对照、MCP 记录、节点 CSV 与代表性模型）
python examples/05_live_verification_matrix.py --output-dir outputs/live-verification
```

矩阵保留悬臂梁粗网格对照，并逐项报告是否达到容差。任一工况超差时，脚本返回非零退出码。可用 `--case` 在新会话中复跑指定工况。

---

## 学术引用与开源协议

<img src="docs/images/canva-joule.png" align="right" width="180" alt="项目电热概念插画，由 Canva 生成">

如果本项目对你的科研或工程有帮助，可使用 GitHub 页面右侧的 **Cite this repository** 引用（基于 [CITATION.cff](CITATION.cff)）。

本项目基于 [MIT License](LICENSE) 开源。
