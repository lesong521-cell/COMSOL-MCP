<p align="center">
  <picture>
    <source media="(max-width: 700px) and (prefers-color-scheme: dark)" srcset="docs/images/hero-dark-compact.webp">
    <source media="(max-width: 700px)" srcset="docs/images/hero-light-compact.webp">
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.webp">
    <img src="docs/images/hero-light.webp" width="100%" alt="comsol-mcp · 让 AI 助手接入 COMSOL Multiphysics。叶轮为 AI 生成的概念图。">
  </picture>
</p>

<p align="center">
  <strong>用 AI 助手构建并求解 COMSOL 模型。</strong><br>
  无需许可证即可试用 34 个工具。连接已授权的工作站后，可导出场数据与模型源码。
</p>

[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-lesong521-cell-comsol-mcp-338ff65d/badge.svg)](https://www.tensorblock.co/mcp/servers/github-lesong521-cell-comsol-mcp-338ff65d)

<p align="center">
  <a href="https://pypi.org/project/comsol-mcp/"><img src="https://img.shields.io/pypi/v/comsol-mcp?style=flat-square&amp;color=2463c5" alt="PyPI"></a>
  <a href="https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml"><img src="https://github.com/lesong521-cell/COMSOL-MCP/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-087e76?style=flat-square" alt="MIT"></a>
</p>

<p align="center">
  <a href="#快速开始"><strong>快速开始</strong></a> ·
  <a href="#工业案例">工业案例</a> ·
  <a href="#工作流程">工作流</a> ·
  <a href="#示例">示例</a> ·
  <a href="#真机验证结果">真机验证</a> ·
  <a href="#生态与第三方收录">第三方评估</a> ·
  <a href="README.md">English</a>
</p>

## 快速开始

### 独立体验 Mock，无需 Codex、COMSOL 或克隆仓库

脚本会自行启动本地 MCP 服务，用**合成数据**演示边长 100 mm 的立方体导热流程。整个过程不会调用 COMSOL 求解器。

1. 安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，打开 [v1.0.0 的 00_mock_mcp_demo.py](https://github.com/lesong521-cell/COMSOL-MCP/blob/v1.0.0/examples/00_mock_mcp_demo.py)，点击 **Download raw file**，把脚本保存到空文件夹。
2. 在该文件夹中打开终端，运行下面的命令。首次运行时，uv 可能会下载 Python 3.12 和依赖包。

```bash
uv run --no-project --isolated --python 3.12 --with comsol-mcp==1.0.0 ./00_mock_mcp_demo.py --output-dir ./mock-run
```

终端应显示 `backend=mock` 和 `midpoint: 350.0 K`。打开 `mock-run/`，检查三个导出文件。

- `temperature_slice.png` 是温度切片图。
- `temperature_nodes.csv` 记录节点坐标和温度。
- `reproduce_heat3d.py` 是供真机复现的脚本。体验时只需查看，执行它需要已授权的 COMSOL 和 `[comsol]` 扩展依赖。

同一目录下的 `server.log` 可用于排查问题。欢迎在[讨论区](https://github.com/lesong521-cell/COMSOL-MCP/discussions/2)反馈操作系统、生成了哪些文件或卡在哪一步，无需上传模型。

### 连接 AI 客户端

安装 [uv](https://docs.astral.sh/uv/) 后，按你使用的客户端选择一条命令。Mock 会生成合成场数据，适合检查工具调用和文件导出。

**Codex CLI**

```bash
codex mcp add comsol-mock -- uvx comsol-mcp serve --backend mock
```

**Claude Code**

```bash
claude mcp add comsol-mock -- uvx comsol-mcp serve --backend mock
```

连接后，把下面这句话发给助手，或查看[完整示例](#示例)。

> 用 comsol-mock 建立一个 100 × 20 × 20 mm 的三维导热模型。两端分别设为 300 K 和 400 K，划分网格，先预检再求解。把温度切片、节点数据和复现脚本分别保存为 PNG、CSV 和 Python 文件。

<details>
<summary>查看离线演示</summary>

**离线演示（Mock）** · 使用合成数据，从选择边界、运行预检到导出温度切片。

![离线演示展示 MCP 连接、边界选择、预检和温度切片导出。数据由 Mock 合成。](docs/images/mock-mcp-demo.gif)

</details>

<details>
<summary><strong>其他客户端</strong> · Claude Desktop、Cursor、Cline、Cherry Studio、OpenCode</summary>

从下列配置中复制 `comsol-mock` 条目，合并到已有配置中。`comsol` 条目需要先安装真机依赖。

- [Claude Desktop](integrations/claude-desktop/claude_desktop_config.json) 使用 `claude_desktop_config.json`。
- [Cursor](integrations/cursor/mcp.json) 使用项目的 `.cursor/mcp.json` 或用户目录的 `~/.cursor/mcp.json`。Cline、Cherry Studio 可参考同一条目的命令和参数。
- [OpenCode](integrations/opencode/opencode.json) 使用项目根目录的 `opencode.json`。
- [Codex 配置](integrations/codex/config.toml.example)和[建模指引](integrations/codex/SKILL.md)适用于已安装命令行工具的环境。另见 [Claude Code 接入说明](integrations/claude-code/README.md)。

</details>

<details>
<summary><strong>独立运行</strong> · pip、Docker、离线检查与源码演示</summary>

本地安装需要 [Python 3.10+](pyproject.toml)。如果客户端会自动启动服务，无需再手动启动。以下方式可分别使用。

```bash
# 通过 stdio 启动 Mock 服务
uvx comsol-mcp serve --backend mock

# 安装命令行工具，离线检查模型，无需启动 JVM
python -m pip install -U comsol-mcp
comsol-mcp doctor --backend mock
comsol-mcp inspect path/to/model.mph

# Docker
docker run -i --rm ghcr.io/lesong521-cell/comsol-mcp:latest
```

[从 GitHub Releases 下载 wheel](https://github.com/lesong521-cell/COMSOL-MCP/releases/latest)，或从源码运行[导热演示](examples/00_mock_mcp_demo.py)。

```bash
git clone https://github.com/lesong521-cell/COMSOL-MCP.git comsol-mcp
cd comsol-mcp
python -m pip install -e ".[dev]"
python examples/00_mock_mcp_demo.py
```

演示将温度切片、节点 CSV 和 `mph` 脚本写入 `outputs/mock-demo/`。

</details>

<details>
<summary><strong>真机接入</strong> · COMSOL 工作站、桌面联动与远程连接</summary>

在有 COMSOL 许可证的工作站安装依赖并检查 COMSOL Multiphysics® 连接。接着选择对应的客户端注册命令。

```bash
python -m pip install -U "comsol-mcp[comsol]"
comsol-mcp doctor --check-live
```

**Codex CLI**

```bash
codex mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

**Claude Code**

```bash
claude mcp add comsol -- comsol-mcp serve --session client-server --cores 4
```

默认的 `client-server` 会话可避开 COMSOL 6.4 内嵌 JVM 初始化传热接口时的已知问题。[技术说明](SPEC.md)

**共享桌面会话**　先启动 `comsol mphserver -port 2036`，在 COMSOL Desktop 的「文件 → 客户端-服务器 → 连接到服务器」连接该端口，再让 MCP 服务接入同一会话。

```bash
comsol-mcp serve --comsol-port 2036 --cores 4
```

**远程连接**　在工作站上设置 Bearer 令牌和工作区目录，通过 HTTPS 反向代理或 SSH 隧道连接。共享同一服务进程的授权客户端可以访问彼此的模型和任务。详见[安全说明](SECURITY.md)。

```bash
export COMSOL_MCP_AUTH_TOKEN="replace-with-strong-secret"
comsol-mcp serve --transport streamable-http --host 127.0.0.1 --port 8000 --cores 8 \
  --workspace-dir /path/to/simulations
```

</details>

<details>
<summary>远程集群与 Slurm</summary>

[配置远程集群](docs/verification/remote-hpc-slurm.md#中文说明) · [求解与重载记录](docs/verification/remote-hpc-summary.json)

免密 SSH 可用批处理模式。用 `comsol-mcp hpc init --ssh-target user@login --remote-workdir /scratch/user/comsol --scheduler slurm --output hpc.toml --check` 建档并体检。调参后从检查点继续，多个场和积分可以合并提交。双因素认证或 Windows 原生 SSH 用户可用长驻会话。COMSOL 6.4 求解、重载和无头连接在 Windows 上验证，Linux Slurm 调度采用模拟测试。

</details>

## 工业案例

在 COMSOL 6.4 中通过 MCP 求解官方教程模型。点击查看大图。

<p align="center">
  <a href="docs/images/industrial-motor.png"><img src="docs/images/industrial-motor.png" width="32%" alt="永磁电机磁通密度"></a>
  <a href="docs/images/industrial-vane.png"><img src="docs/images/industrial-vane.png" width="32%" alt="涡轮静叶总位移"></a>
  <a href="docs/images/industrial-brake.png"><img src="docs/images/industrial-brake.png" width="32%" alt="制动盘表面温度，隐藏摩擦片"></a>
</p>

| 真机案例 | 图示工况 | 峰值 |
| --- | --- | ---: |
| 永磁电机 · 磁通密度 | 初始电角度 200° | 1.930 T |
| 涡轮静叶 · 总位移 | 燃气 1150 K，冷却介质 650 K | 2.694 mm |
| 盘式制动器 · 盘面温度 | 3.40 s，隐藏摩擦片 | 407.74 K |

[复现步骤与制动盘测线偏差](docs/verification/industrial.md#中文说明) · [示例 18](examples/18_industrial_gallery.py) · [求解数据](docs/verification/industrial.csv)

### 双热臂微执行器

两条细臂受热后比冷臂膨胀得更多，带动结构弯曲。

[![5 V 双热臂微执行器，左上电势、右上温度、左下总位移、右下 von Mises 应力](docs/images/actuator-5v.png)](docs/images/actuator-5v.png)

**5 V 工况**　电势峰值 5 V，温度峰值 543.92 K，最大总位移 1.464 µm，von Mises 应力峰值 100.96 MPa。

[复现示例 15](docs/verification/actuator.md#中文说明) · [三档电压数据](docs/verification/actuator.csv) · [COMSOL 官方模型 8493](https://www.comsol.com/model/thermal-actuator-parameterized-8493)

<a name="为什么选择-comsol-mcp"></a>
<a name="系统架构与工作流"></a>

## 工作流程

<picture>
  <source media="(max-width: 640px)" srcset="docs/images/workflow-zh-compact.svg">
  <img src="docs/images/workflow-zh.svg" width="100%" alt="MCP 客户端把建模和预检请求交给 comsol-mcp，选择 Mock 合成数据或由 COMSOL 真机求解，最后导出 PNG 和 CSV。">
</picture>

1. **检查边界**　按位置选取端面。如果端面被分成多块，先核对总面积，再做求解前检查。
2. **选择结果**　如果模型包含多项研究，先核对数据集，再从同一个解中读取和导出场数据。
3. **复现模型**　导出独立的 Python 脚本，在工作站上还可导出 COMSOL 原生 Java 源码。

<details>
<summary>工具调用顺序、参数扫描与文件追踪</summary>

在 `study_solve` 之前显式调用 `model_preflight_check`。读场与导出使用相同的 `dataset_tag` 和从 1 开始的 `solution_index`。`export_script` 生成 `mph` Python 脚本，`export_java` 仅在真机上可用。

`model_manage(action="inspect")` 返回的 `data.tree.solution_datasets` 列出研究与数据集的对应关系。重开含多个解的模型后，先检查该列表。对于复数场，明确指定 `abs()`、`real()` 或 `imag()`。[多研究选解说明](docs/verification/field-results.md#中文说明)

> 打开已有的 .mph 模型，确认研究和数据集。把参数 T_hot 依次设为 350、400、450、500 K。每次预检后求解，汇总温度最小值、最大值和均值。

覆盖保存模型时可用 `.bak-*` 备份恢复原文件。用导出文件的 SHA-256 和 `model_fingerprint` 追踪输出与模型状态。旧版模型请另存副本。分享 Java 文件前检查路径和操作历史。

</details>

<a name="可直接运行的示例脚本"></a>

## 示例

| 示例源码 | 运行模式 |
| --- | --- |
| [00 · 通过 stdio 运行导热演示](examples/00_mock_mcp_demo.py) | Mock |
| [01 · 三维稳态导热](examples/01_heat_conduction_3d.py) | Mock / 真机 6.4 |
| [02 · 悬臂梁弯曲](examples/02_cantilever_beam_3d.py) | Mock / 真机 6.4 |
| [03 · 平行板静电场](examples/03_parallel_plate_capacitor_3d.py) | Mock / 真机 6.4 |
| [04 · 铝棒热膨胀](examples/04_coupled_thermal_expansion_3d.py) | Mock / 真机 6.4 |
| [05 · 四类物理场的 16 个验证工况](examples/05_live_verification_matrix.py) | 真机 6.4 |
| [06 · 已有模型的参数扫描](examples/06_parametric_sweep.py) | Mock / 真机 6.4 |
| [07 · 分区硅片导热](examples/07_chip_tsv_thermal.py) | Mock / [真机 6.4](#chip-inspect) |
| [08 · 三档电压下的焦耳热](examples/08_joule_heating.py) | Mock / 真机 6.4 |
| [09 · 封闭端声管频域扫描](examples/09_acoustic_duct.py) | Mock / 真机 6.4 |
| [10 · 等温 SOFC 极化曲线](examples/10_sofc_polarization.py) | Mock / 真机 6.4 |
| [11 · 波动光学薄膜反射与透射扫描](examples/11_wave_optics.py) | Mock / 真机 6.4 |
| [12 · 微通道双向流固耦合](examples/12_fsi.py) | 真机 6.4，需自带教程模型 |
| [13 · 电解槽极化曲线扫参（1D PEMWE / 2D 碱性 / 二次电流+产热）](examples/13_electrolyzer_polarization.py) | Mock / 真机 6.4 |
| [14 · 电解槽多物理场仿真可视化合集](examples/14_electrolyzer_showcase_3d.py) | Mock / 真机 6.4 |
| [15 · 双热臂微执行器电—热—力耦合](examples/15_thermal_actuator.py) | [真机 6.4，需自带教程模型](docs/verification/actuator.md#中文说明) |
| [16 · 批处理与无头连接](examples/16_remote_hpc_batch_verify.py) | [Windows 真机与调度模拟](docs/verification/remote-hpc-slurm.md) |
| [17 · 空气电池阴极](examples/17_air_battery_cathode.py) | [真机与负对照](docs/verification/air-cathode.md) |
| [18 · 永磁电机、涡轮静叶与盘式制动器](examples/18_industrial_gallery.py) | [真机 6.4，需自带教程模型](docs/verification/industrial.md#中文说明) |
| [19 · 光伏组件载荷仿真（IEC 61215 风雪大挠度与模态）](examples/19_pv_module_load.py) | [Mock / 真机 6.4](docs/verification/pv-module-load.md#中文说明) |
| [20 · 静电力、动网格与 MEMS 吸合电压仿真](examples/20_electrostatic_force.py) | [Mock / 真机 6.4](docs/verification/electrostatic-force.md#中文说明) |
| [21 · 电磁仿真（平行导线、感应加热、RF 谐振腔、亥姆霍兹线圈）](examples/21_electromagnetics.py) | [Mock / 真机 6.4](docs/verification/electromagnetics.md#中文说明) |
| [22 · 锂结晶/锂析出、枝晶生长、脉冲反镀与 Sand 时间](examples/22_lithium_plating.py) | [Mock / 真机 6.4](docs/verification/lithium-plating.md#中文说明) |
| [23 · 超声无损检测（脉冲回波、PZT-5H、45° 斜探头、水浸耦合、Lamb 波色散）](examples/23_ultrasonic_ndt.py) | [Mock / 真机 6.4](docs/verification/ultrasonic-ndt.md#中文说明) |
| [Java · 独立复算焦耳热](examples/java/README.md#中文说明) | 真机 6.4 |

## 真机验证结果

<p align="center">
  <strong>COMSOL 6.4 实测</strong> · <a href="#另外-16-个稳态工况">稳态&nbsp;15/16</a> · <a href="#真机验证结果">焦耳热&nbsp;3/3</a> · <a href="#duct-and-sofc">声学&nbsp;3/3 · SOFC&nbsp;8/8</a> · <a href="#electrolyzer">三维水电解槽</a> · <a href="#wave-optics">波动光学&nbsp;9/9</a>
</p>

### 电磁仿真（COMSOL 6.4 原生实机原图）

COMSOL 6.4.0.293 实测覆盖：**2D 平行载流导线**（安培力相对误差 **`0.283%`**，牛顿第三定律 **`0.042%`**）、**2D 轴对称感应加热**（`10 kHz, 800 A`，`Q_em = Q_conv = 17.043924 W`，显式 `2*pi*r` 守恒误差 **`6.06e-12`**，含漏加 `AmperesLawSolid` 得 `0 W` 负对照）、**3D WR-90 矩形射频谐振腔**（**`9.2727 GHz`**, 误差 `0.0058%`；**`Q = 7769.73`**, 误差 `0.0030%`）以及官方 `helmholtz_coil.mph`——以下全部为 `result_export(format="native_png")` 导出的 COMSOL 原生实机原图。

<p align="center">
  <a href="docs/images/em-parallel-wires-2d-native.png"><img src="docs/images/em-parallel-wires-2d-native.png" width="32%" alt="COMSOL 6.4 原生 2D 平行载流导线磁密与 Az 等值线"></a>
  <a href="docs/images/em-induction-bfield-3d-native.png"><img src="docs/images/em-induction-bfield-3d-native.png" width="32%" alt="COMSOL 6.4 原生 3D 剖视感应加热工件与线圈磁通密度"></a>
  <a href="docs/images/em-cavity-resonator-3d-native.png"><img src="docs/images/em-cavity-resonator-3d-native.png" width="32%" alt="COMSOL 6.4 原生 3D WR-90 射频谐振腔 TE101 电场模"></a>
</p>

<p align="center">
  <a href="docs/images/em-induction-heating-3d-native.png"><img src="docs/images/em-induction-heating-3d-native.png" width="49%" alt="COMSOL 6.4 原生 3D 剖视感应加热工件温度场"></a>
  <a href="docs/images/em-helmholtz-coil-3d-native.png"><img src="docs/images/em-helmholtz-coil-3d-native.png" width="49%" alt="COMSOL 6.4 原生 3D 亥姆霍兹线圈磁场图"></a>
</p>

[复现示例 21 与 API 防护](docs/verification/electromagnetics.md#中文说明) · [平行导线 CSV](docs/verification/em-parallel-wires-2d.csv) · [感应加热 CSV](docs/verification/em-induction-heating-2daxi.csv) · [射频腔 CSV](docs/verification/em-cavity-resonator-3d.csv)

### 锂结晶、枝晶生长与脉冲反镀抑制（COMSOL 6.4 原生实机原图）

COMSOL 6.4.0.293 瞬态变形网格实测对比：**DC 直流锂枝晶**（尖端 `4.000 → 10.299 µm`，凸起净增 `+0.149 µm`，法拉第误差 `3.74%`）、**双物理场脉冲反镀**（凸起净降 **`-0.311 µm`**，整平 `-7.8%`）、**静态负对照**（`dy = 0`）、**2D 二元 LiPF₆ Nernst-Planck 三次电流分布**（Li⁺ 耗竭 **`12.74%`**，尖锐枝晶头）以及 **1D Sand 时间解析对比**（`621.27` vs `614.19 mol/m³`，最大误差 **`1.15%`**）。

<p align="center">
  <a href="docs/images/li-dendrite-dc-2d-native.png"><img src="docs/images/li-dendrite-dc-2d-native.png" width="49%" alt="COMSOL 6.4 原生 2D 直流锂枝晶变形网格与流线"></a>
  <a href="docs/images/li-dendrite-pulse-2d-native.png"><img src="docs/images/li-dendrite-pulse-2d-native.png" width="49%" alt="COMSOL 6.4 原生 2D 脉冲反镀整平锂沉积"></a>
</p>

<p align="center">
  <a href="docs/images/li-dendrite-tertiary-conc-native.png"><img src="docs/images/li-dendrite-tertiary-conc-native.png" width="49%" alt="COMSOL 6.4 原生 2D 二元 LiPF6 浓差极化与尖锐锂枝晶"></a>
  <a href="docs/images/li-plating-1d-onset-native.png"><img src="docs/images/li-plating-1d-onset-native.png" width="49%" alt="COMSOL 6.4 原生 1D Li+ 浓差耗竭曲线"></a>
</p>

[复现示例 22 与 API 防护](docs/verification/lithium-plating.md#中文说明) · [直流 CSV](docs/verification/li-dendrite-dc-2d.csv) · [脉冲反镀 CSV](docs/verification/li-dendrite-pulse-2d.csv) · [三次分布 CSV](docs/verification/li-dendrite-tertiary-2d.csv) · [1D Sand CSV](docs/verification/li-plating-1d-onset.csv)

### 超声无损检测仿真（COMSOL 6.4 原生实机原图）

COMSOL 6.4.0.293 实测覆盖：**2D 脉冲回波探伤**（`500 kHz` 碳钢、`10 mm` 零厚度 `Fracture` 裂纹、差分 A 扫反演深度 **`15.71 mm`** vs `15.00 mm`，`cp`/`cs` 误差 `8.39e-7`/`7.41e-7`）、**2D PZT-5H 压电换能器耦合**（`VectorBase` + `outofplane="1"` + 列主序 `StressCharge.eES`，`cp`/`cs` 误差达机器精度 `5.87e-16`/`1.46e-16`，底面到时 `7.06 µs` vs `7.03 µs`）、**45° 斜探头横波折射**（`28°` PMMA 楔块，纯横波 `44.80°`，声束指向性 `2.69×`）、**水—铝水浸声固耦合**（`AcousticStructureBoundaryTimeExplicit`，含 `0 m/s` 无耦合负对照）、**Lamb 波 `ModeAnalysis`**（`100–400 kHz`，**A0 `0.0042%`**、**S0 `0.00015%`**）以及官方 `piezoacoustic_transducer.mph`（`pg3`）。

<p align="center">
  <a href="docs/images/ut-pulse-echo-defect-native.png"><img src="docs/images/ut-pulse-echo-defect-native.png" width="32%" alt="COMSOL 6.4 原生 2D 脉冲回波裂纹散射速度场"></a>
  <a href="docs/images/ut-pulse-echo-pzt5h-native.png"><img src="docs/images/ut-pulse-echo-pzt5h-native.png" width="32%" alt="COMSOL 6.4 原生 2D PZT-5H 压电换能器辐射声场"></a>
  <a href="docs/images/ut-angle-beam-45deg-native.png"><img src="docs/images/ut-angle-beam-45deg-native.png" width="32%" alt="COMSOL 6.4 原生 2D 45 度斜探头横波直击底部裂纹"></a>
</p>

<p align="center">
  <a href="docs/images/ut-immersion-water-p-native.png"><img src="docs/images/ut-immersion-water-p-native.png" width="32%" alt="COMSOL 6.4 原生 2D 水浸超声水中声压波包"></a>
  <a href="docs/images/ut-lamb-mode-native.png"><img src="docs/images/ut-lamb-mode-native.png" width="32%" alt="COMSOL 6.4 原生 2D 400 kHz Lamb 波 A0 模态截面"></a>
  <a href="docs/images/ut-official-piezoacoustic-3d-native.png"><img src="docs/images/ut-official-piezoacoustic-3d-native.png" width="32%" alt="COMSOL 6.4 原生 3D 官方 piezoacoustic_transducer.mph 剖视声压图"></a>
</p>

[复现示例 23 与 API 防护](docs/verification/ultrasonic-ndt.md#中文说明) · [脉冲回波 CSV](docs/verification/ut-pulse-echo-defect.csv) · [PZT-5H CSV](docs/verification/ut-pulse-echo-pzt5h.csv) · [斜探头 CSV](docs/verification/ut-angle-beam-45deg.csv) · [水浸 CSV](docs/verification/ut-immersion-water-al.csv) · [Lamb 色散 CSV](docs/verification/ut-lamb-dispersion-2d.csv)

### 静电力与 MEMS 吸合电压仿真

AI 助手如何稳定构建 `Electrostatics` + `SolidMechanics` + 动网格耦合模型，并避开 COMSOL 6.4 的静默 API 陷阱？COMSOL 6.4.0.293 实测覆盖三大拓扑：**3D 平行板** `ForceCalculation` 与空气侧麦克斯韦应力 `es.dnTz` 误差仅 **`7.09e-10`**（空气）/ **`1.37e-9`**（`SiO2`，经 `ChargeConservationSolid` 精确 `3.9000×` 缩放），并拦截 `es.unTz = 0.0 N` 静默归零陷阱；**3D 悬臂梁**漏加 `DeformingDomain` 时 preflight 自动告警、电容死锁且位移低估 **`44.3%`**（`-0.406 µm` vs `-0.729 µm`；`FreeTet` 模型 `es.C11` 与官方偏差 `0.48%`，位移偏硬 `15.0%`）；**2D MEMS 谐振器**借助两步暖启动 `GlobalEquations` + `FullyCoupled` 在 `35 s` 内追踪 `-0.05 → -0.45`（含失稳后半支），吸合拐点 **`Vpi = 63.3738 V @ vrel = -0.370`**，与官方 `63.4868 V` 误差仅 **`0.178%`**。

<p align="center">
  <a href="docs/images/es-cantilever-slices-native.png"><img src="docs/images/es-cantilever-slices-native.png" width="32%" alt="COMSOL 6.4 原生导出 3D 静电驱动悬臂梁 6.1 V 多切片动网格位移"></a>
  <a href="docs/images/es-rf-switch-native.png"><img src="docs/images/es-rf-switch-native.png" width="32%" alt="COMSOL 6.4 原生导出 3D RF MEMS 开关吸合位移"></a>
  <a href="docs/images/es-cap-pressure-native.png"><img src="docs/images/es-cap-pressure-native.png" width="32%" alt="COMSOL 6.4 原生导出 3D 电容式压力传感器膜片位移"></a>
</p>

<p align="center">
  <a href="docs/images/es-cantilever-3d-native.png"><img src="docs/images/es-cantilever-3d-native.png" width="49%" alt="COMSOL 6.4 原生导出 3D 静电驱动悬臂梁 6.1 V 位移场（10 倍变形）"></a>
  <a href="docs/images/es-pull-in-2d-native.png"><img src="docs/images/es-pull-in-2d-native.png" width="49%" alt="COMSOL 6.4 原生导出 2D MEMS 谐振器吸合峰值位移场（63.49 V）"></a>
</p>

[![comsol-mcp 2D MEMS 吸合电压验证看板：折叠分岔 Vdc-vrel 曲线、静电力、电场能量与峰值 von Mises 应力](docs/images/es-pull-in-dashboard.png)](docs/images/es-pull-in-dashboard.png)

[复现示例 20 与 8 项自动防护陷阱](docs/verification/electrostatic-force.md#中文说明) · [平行板四路 CSV](docs/verification/es-parallel-plate.csv) · [悬臂梁 CSV](docs/verification/es-cantilever-3d.csv) · [2D 吸合 CSV](docs/verification/es-pull-in-2d.csv)

### 光伏组件机械载荷（IEC 61215）

带 6063 铝边框的 2 × 1 m 光伏组件在 `-2400 Pa` 背面风揭与 `+5400 Pa` 正面雪载下如何变形？借助三维薄层六面体扫掠网格与几何非线性连续扫参，COMSOL 6.4 实测简支玻璃板与 Navier 解析解误差仅 **0.029%**，5 层组件 `+5400 Pa` 挠度较线性小变形对照组收敛 **4.66 倍**（`8.66 mm` vs `40.36 mm`），并清晰复现 4 点夹具组件背面风载硅片受拉隐裂不对称效应（`-2400 Pa` 硅片 $\sigma_1 = 108.97\text{ MPa}$ vs `+2400 Pa` `54.70 MPa`），全档支反力平衡误差 $\le 5.20 \times 10^{-7}$。

[![COMSOL 6.4 三维带铝边框光伏组件 IEC 61215 机械载荷看板：5400 Pa 全尺寸挠度云图、四点夹具厚度峰值第一主应力包络、双向风雪扫参曲线与分层安全系数及模态特征频率](docs/images/pv-framed-dashboard.png)](docs/images/pv-framed-dashboard.png)

[复现示例 19 与双玻 POE 对照](docs/verification/pv-module-load.md#中文说明) · [带边框四点夹具 CSV](docs/verification/pv-framed-clamp.csv) · [双玻组件 CSV](docs/verification/pv-dual-glass.csv)

### 三维水电解槽

2.0 V 下，交错电极之间的电流集中在哪里？COMSOL 6.4 真机求解得到最高温度 **335.61 K**，两极积分电流偏差 **0.00924%**。

[![三维电解质表面电流密度与电化学产热温度场](docs/images/comsol-electrolyzer-3d.png)](docs/images/comsol-electrolyzer-3d.png)

[复现实验](docs/verification/electrolyzer.md#中文说明) · [下载场数据](docs/verification/electrolyzer.md#download-the-fields) · [建模指令](#electrolyzer)

### 空气电池阴极

![1.0 V 下的氧浓度和电解液电流密度](docs/images/comsol-air-cathode-3d.png)

在 1.0 V 下，三维模型的电流密度为 **0.177 A/cm²**。[复现示例 17 与关闭耦合的对照](docs/verification/air-cathode.md#中文说明) · [三维数据](docs/verification/air-cathode-3d.csv)

### 焦耳热与解析解

**电压加倍，峰值温升会怎样变化？** 在这根电导率和热导率恒定的导体上，电压从 **1 V** 升至 **2 V**，峰值温升从 **12.5 K** 升至 **50.0 K**。两端均保持 300 K，侧面绝热、绝缘。

<picture>
  <source media="(max-width: 640px)" srcset="docs/images/joule-profile-compact.svg">
  <img src="docs/images/joule-profile.svg" width="100%" alt="0、1、2 V 下导出节点与解析解吻合，峰值温度分别为 300、312.5、350 K。">
</picture>

实线表示解析解，圆点取自 Windows 上 **COMSOL 6.4.0.293** 的导出节点。每组有 15,191 个温度点，2 V 时最大温度残差为 **0.0000917 K**。宽屏左图显示 2 V 下的导体表面温度，三角连线由导出节点重建。

[运行 Python 算例](examples/08_joule_heating.py) · [查看三组 CSV 结果](docs/verification/joule.csv) · [求解设置与误差判据](docs/verification/multiphysics.md#中文说明) · [Java 独立复算](examples/java/README.md#中文说明)

<details>
<summary>复现焦耳热算例，检查禁用耦合后的结果</summary>

在已安装真机依赖的仓库根目录运行，指定新的输出目录。

```bash
python examples/08_joule_heating.py --live --comsol-version 6.4 --export-java --output-dir outputs/joule
```

电导率为 1000 S/m，热导率为 10 W/(m·K)。稳态相对容差收紧至 `1e-6` 后，三组电压均通过原判据。2 V 时最大电势残差为 0.24 µV。独立 Java 批处理得到中心温升 49.966 K，体积分功率 15.998 W。禁用耦合后温升为 −0.000438 K，按预期未通过检查。

也可以让已连接真机的助手建模。

> 建立一个 100 × 20 × 20 mm 导体，电导率为 1000 S/m，热导率为 10 W/(m·K)。两端保持 300 K，在 x_min 和 x_max 分别施加 0 V 和 2 V。耦合焦耳热，预检后求解，报告峰值温升并导出 Java 源码。

</details>

### 微通道内的双向流固耦合

示例 12 在模型副本中读取层流、固体力学和 4 条耦合边，确认 `FullyCoupled` 后运行瞬态研究。0.215 s 和 4 s 时，结构最大位移分别为 **15.37 µm** 和 **8.26 µm**。这两帧的流体网格与固体水平位移最大值均通过 5% 一致性检查。算例沿用已有的 ALE 动网格设置，未验证从零自动建模。

[运行示例 12](examples/12_fsi.py) · [工况与判据](docs/verification/fsi.md#中文说明) · [三帧数据](docs/verification/fsi.csv)

<a name="wave-optics"></a>

### 波动光学与薄膜干涉

![200 nm 介质薄膜的反射率与透射率随波长变化，COMSOL 求解点与解析曲线对照](docs/images/wave-optics.svg)

光垂直入射到折射率 1.5、厚度 200 nm 的无损薄膜上。波长从 400 nm 变到 600 nm 时，反射率从 **14.81% 降至接近零**。示例 11 通过 MCP 自动建模、扫描 9 个波长，分别从入口和出口复电场计算反射率与透射率。与解析解相比，最大绝对误差为 **0.082 个百分点**，9 个波长均通过能量守恒检查。

[运行示例 11](examples/11_wave_optics.py) · [复现步骤与数值偏差](docs/verification/wave-optics.md#中文说明) · [九组结果 CSV](docs/verification/wave-optics.csv)

<a name="duct-and-sofc"></a>

### 压力声学与固体氧化物燃料电池（SOFC）

![三个频点的声管轴向声压，以及 800 °C 下 SOFC 的八点极化曲线](docs/images/acoustics-sofc-zh.svg)

圆点为 **COMSOL 6.4 真机结果**，曲线为参考解。400 Hz 时，声管封闭端与入口反相，导出声压实部能保留这个符号变化。三个频点的最大绝对误差为 **0.000178 Pa**。

等温 SOFC 算例采用固定气体活度和示例参数。在八个采样点中，**0.50 V** 下的功率密度最高，为 **0.478 W/cm²**。保留电极反应的默认温度时，七个带载点全部超差。

[复现步骤与模型边界](docs/verification/acoustics-sofc.md#中文说明) · [声管 CSV](docs/verification/acoustic-duct.csv) · [SOFC CSV](docs/verification/sofc.csv) · [温度设置失败对照](docs/verification/sofc-default-reaction.csv)

<a name="electrolyzer"></a>

### 电解槽多物理场仿真（`WaterElectrolyzer` 与电化学产热耦合）

![COMSOL 6.4 电解槽多物理场仿真结果：2D 交错肋-流道电解液电势与电流流线、电流密度幅值、电化学产热耦合温度场及 1D PEMWE 极化曲线与过电势分解](docs/images/comsol-electrolyzer-multiphysics.png)

COMSOL 6.4.0.293 电解槽真机算例：2D 交错肋-流道电解槽（2.0 V、333.15 K 下 `SecondaryCurrentDistribution` + `HeatTransfer` 与 `ElectrochemicalHeating` 电化学产热耦合）及 1D PEMWE（`WaterElectrolyzer`，1.45–2.05 V）极化曲线与过电势分解。

[运行示例 14](examples/14_electrolyzer_showcase_3d.py) · [运行示例 13（PEM1D / Alkaline2D / SCD 产热）](examples/13_electrolyzer_polarization.py)

[真机验证与极化 CSV](docs/verification/electrolyzer.md#中文说明) · [三维电流守恒](docs/verification/electrolyzer/rib3d.csv)

**复制给能访问仓库和本机 COMSOL 的编程助手**

> 参照示例 14，用 COMSOL 6.4 真机建立 6 × 8 × 2.4 mm 三维电解质，核对上方中央阳极、下方两侧阴极和三个恒温面的选区。耦合二次电流分布与电化学产热，在 2.0 V 和 333.15 K 冷却边界下求解。分别积分两极电流，报告守恒偏差和最高温度，保存 MPH、CSV 和高清图。真机不可用时停止并说明原因。

> 按示例 13 将一维 PEM 和二维碱性电解槽分别从 1.50 V 扫到 2.00 V，步长 0.10 V。分目录保存极化曲线和 CSV，核对 PEM 欧姆压降和碱性槽两极电流守恒。

三维模型用边界条件表示肋和流道位置，未求解流动或气泡。理论产氢量按法拉第定律换算，尚无实物标定。

### 另外 16 个稳态工况

导热、静电、悬臂梁和热膨胀共 **15/16** 个工况达到容差。唯一超差的是 36 单元悬臂梁，位移误差 **3.44%**，超过 3% 限值。加密到 421 个单元后误差降至 **0.67%**。

<picture>
  <source media="(max-width: 700px)" srcset="docs/images/beam-check-zh-compact.svg">
  <img src="docs/images/beam-check-zh.svg" width="100%" alt="同一载荷下，单元数为 36、88、128、421 时，梁端位移相对误差依次为 3.44%、0.95%、0.90%、0.67%。">
</picture>

图中四组网格使用相同载荷。第五个悬臂梁工况把载荷减半，检验位移是否也减半。

[验证方法](docs/verification/comsol-64-windows.md#中文说明) · [全部工况 CSV](docs/verification/cases.csv) · [重复运行校验值](docs/verification/repeatability.csv)

<details>
<summary><strong>铝棒热膨胀</strong> · 温度场、位移场与一维解析解</summary>

<a name="comsol-64-真机算例"></a>

<p align="center">
  <a href="docs/images/thermal-bar-temperature.png"><img src="docs/images/thermal-bar-temperature.png" width="49%" alt="铝棒温度 (K)"></a>
  <a href="docs/images/thermal-bar-displacement.png"><img src="docs/images/thermal-bar-displacement.png" width="49%" alt="铝棒总位移 (µm)"></a>
</p>

100 × 20 × 20 mm 铝棒一端固定在 300 K，另一端自由并加热至 400 K。温度范围为 300.000–399.993 K。自由端平均轴向位移为 **115.069 µm**，一维参考值为 115.000 µm。最大位移幅值为 118.139 µm。两次 stdio 和一次 HTTP 运行导出的轴向位移 CSV 校验值一致。

[温度切片](docs/images/coupled_temperature.png) · [位移切片](docs/images/coupled_displacement.png) · [轴向位移 CSV](docs/verification/thermal-expansion-100k.csv) · [算例源码](examples/04_coupled_thermal_expansion_3d.py)

```bash
python examples/04_coupled_thermal_expansion_3d.py --live --output-dir outputs/bench04
```

</details>

<a id="chip-inspect"></a>

### 漏选两个圆面会怎样？

示例 07 把均匀硅片分为两个区域。第一次选择边界时，底面恒温与顶面热流各漏掉一个圆面。按位置补全端面后，温度误差超过 **0.001 K** 的节点从 **7,136 个降至 0 个**。

**新版如何拦截漏选**　示例 07 用 `boundary_inspect` 查找 `z_max`，要求顶面包含两块、总面积为 3,600 µm²。只提交其中一块时，`boundary_add` 会在建条件前拒绝请求。底面同样检查。COMSOL 6.4 复跑时，底面回读为 `[3, 8]`，顶面为 `[4, 9]`。这些编号仅属于本次几何，其他模型须重新查询。

<picture>
  <source media="(max-width: 700px)" srcset="docs/images/chip-residual-zh-compact.webp">
  <img src="docs/images/chip-residual-zh.webp" width="100%" alt="漏选与补全端面时的硅片顶面绝对温差。两次各对照 24,673 个节点。">
</picture>

两张图共用平方根色标，深色圆圈标出分区。颜色显示顶面相对完整端面解析解的绝对误差，计数覆盖全部节点。两次求解的边界条件不同。两个区域均用硅，不含铜和接触热阻。最大绝对误差从 **0.01476 K** 降至 **0.000005 K**。

[运行硅片算例](examples/07_chip_tsv_thermal.py) · [核对选面与解析解](docs/verification/field-results.md#split-chip-faces) · [漏选数据](docs/verification/chip-partial.csv.gz) · [补全数据](docs/verification/chip-full.csv.gz)

<details>
<summary><strong>如何选对 10 Hz 的解？</strong> · 稳态与频域结果对照</summary>

这根钢梁先求稳态，再做两档频率扫描。默认数据集仍指向稳态解。本次运行的对应关系如下。

| 工况 | 数据集 | 解序号 | 位移峰值 (µm) |
| --- | --- | ---: | ---: |
| 稳态 | `dset1` | 1 | 5.063538 |
| **10 Hz** | **`dset2`** | **1** | **5.063729** |
| 20 Hz | `dset2` | 2 | 5.064302 |

用 `model_manage(action="inspect")` 核对实际标签。在本例中，给 `field_evaluate` 和 `result_export` 都传入 `dataset_tag="dset2"`、`solution_index=1`。10 Hz 的 CSV 峰值与取值结果在相对容差 10⁻⁷ 内一致。此项验证选解和导出的一致性，尚未独立验证动力学精度。

[查看选解步骤与原始记录](docs/verification/field-results.md#中文说明)

</details>

<details>
<summary>非等温流中的温度响应</summary>

[非等温流](docs/verification/multiphysics.md#中文说明)入口速度从零升至 1 µm/s 后，同一探针节点从 305.034 K 降至 304.429 K，峰值流速为 1.658 µm/s。

</details>

<a name="18-个核心-mcp-工具一览"></a>

## 工具与资源

<details>
<summary>34 个 MCP 工具，按建模步骤排列</summary>

| 分类 | 工具列表 |
| :--- | :--- |
| **环境与模型** | `comsol_doctor` · `model_create` · `model_manage`（支持 `open` / `save` / `close` / `list` / `inspect` / `inspect_file` / `export_script` / `export_java` / `upload_mph` / `download_mph`） |
| **行业快车道** | `electrolyzer_build` · `electrolyzer_analyze` · `air_cathode_build` · `air_cathode_analyze` · `pv_module_build` · `pv_module_analyze` · `electrostatic_force_build` · `electrostatic_force_analyze` · `electromagnetics_build` · `electromagnetics_analyze` · `lithium_plating_build` · `lithium_plating_analyze` · `ultrasonic_ndt_build` · `ultrasonic_ndt_analyze` |
| **参数与几何** | `param_set` · `geom_add_primitive`（支持一维 `Interval`） · `geom_operation` · `geom_build`（返回域目录与边界目录） |
| **选择集、材料与物理场** | `selection_create` · `material_define`（内置 39 种材料模板，含 `pzt_5h`/`acrylic_pmma`/`carbon_steel`/`alumina_epoxy`/`tungsten_epoxy`/`annealed_copper`/`soft_iron`/`electrical_steel`/`ndfeb_magnet`/`lithium_metal`/`li_pf6_ec_emc`/`nmc_cathode`/`polysilicon`/`silicon_nitride`/`silicon_dioxide`/`solar_glass`/`eva`/`poe`/`tedlar_backsheet`/`aluminum_6063`/`silicone_adhesive`/`nafion_117`/`koh_30wt`） · `physics_add`（含 `Shell`/`LayeredShell`/`InductionCurrents`/`ElectromagneticWaves`/`ElectrodepositionSecondary`/`ElectrodepositionTertiaryNP`/`ElasticWavesTimeExplicit`/`PressureAcousticsTimeExplicit`/`TransientPressureAcoustics`） · `boundary_inspect` · `boundary_add`（支持 `parent_feature` 子特征与按维度结构/静电/波动别名纠偏） · `multiphysics_add`（含动网格、`ElectromechanicalForces`、`PiezoelectricEffectTimeExplicit`、`AcousticStructureBoundaryTimeExplicit`、`VectorBase`、`AbsorbingLayer`、`PML`） |
| **网格、预检与求解** | `mesh_build`（支持 `FreeTet`/`FreeTri`/`Edge`、三维薄层 `swept` 扫掠、二维 `mapped` 映射） · `model_preflight_check` · `study_solve`（同步/异步 `job_id`、多步骤 `steps`、`auxiliary_sweep`、`geometric_nonlinearity`、`ModeAnalysis`） · `job_status` |
| **后处理与导出** | `field_evaluate`（节点统计与最近节点探针）、`field_integrate`（线/面/体积分、平均值、域/边界 `max`/`min` 极值、点值与全局量）、`result_export`（一维曲线 / PNG 切片 / COMSOL 原生 `native_png` / CSV）— 均支持 `dataset_tag` 与从 1 开始的 `solution_index` |

</details>

<details>
<summary>7 个资源、2 个模型 URI 模板和 9 个提示词</summary>

| 资源地址或模板 | 用途 |
| --- | --- |
| `comsol://api/capabilities` | 可选版本、各耦合所需物理场、绑定参数与实测覆盖范围 |
| `comsol://api/verified-tags/6.4` | 旧版 API 标签注册表，附版本备注 |
| `comsol://guides/remote-hpc-slurm` | SSH / Slurm |
| `comsol://guides/live-gui-session` | 共享实时 COMSOL Desktop GUI 会话操作指南（`--comsol-port`） |
| `comsol://knowledge/physics-guides` | 内置物理场快速配置指南（传热、力学、壳与光伏层压件、热膨胀、静电、电磁、层流、声学、超声检测、波动光学、SOFC、电解槽、锂结晶/枝晶、PDE） |
| `comsol://knowledge/troubleshooting` | COMSOL 6.4 / MPh / JPype 高频报错与精准排查库 |
| `comsol://knowledge/best-practices` | 校验优先的仿真工程规范清单 |
| `comsol://model/{model_id}/tree` | 实时结构化模型树 JSON |
| `comsol://model/{model_id}/script` | 实时可独立运行的 `mph` Python 脚本 |

**提示词**　`guided_simulation_workflow` · `troubleshoot_comsol_issue` · `electrolyzer_simulation_workflow` · `air_cathode_simulation_workflow` · `pv_module_load_workflow` · `electrostatic_force_workflow` · `electromagnetics_workflow` · `lithium_plating_workflow` · `ultrasonic_ndt_workflow`

</details>

<a name="comsol-版本兼容性与社区"></a>

## 版本与复现

[更新日志](CHANGELOG.md) · [边界选择迁移指南](docs/verification/field-results.md#boundary-inspection)

**COMSOL 6.4.0.293（Windows）** 有真机数值记录。6.1–6.3 已完成离线选版、错版拦截和 Mock 流程测试。时域显式声固耦合 `AcousticStructureBoundaryTimeExplicit` 与压电耦合 `PiezoelectricEffectTimeExplicit` 已完成 COMSOL 6.4 真机验证（频域 `AcousticStructureBoundary` 通过 `piezoacoustic_transducer.mph` 实测，详见[超声检测验证报告](docs/verification/ultrasonic-ndt.md#中文说明)）。

<details>
<summary>指定 COMSOL 版本与运行测试</summary>

`doctor`、`serve` 与验证脚本支持 `--comsol-version`（可选 `6.1`、`6.2`、`6.3`、`6.4` 或 `auto`，优先级高于环境变量 `COMSOL_MCP_COMSOL_VERSION`）。切换版本需启动新进程。未安装指定版本或运行时版本不匹配时会立即报错拦截。

```bash
python -m pip install -e ".[dev,comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
comsol-mcp serve --comsol-version 6.4 --session client-server
```

<a name="测试"></a>

`v1.0.0` 通过 238 项离线单元与 Mock 集成测试（`1 skipped`）、`ruff` 与 `mypy` 检查，并在 Windows 授权工作站上覆盖 24 项 COMSOL 6.4 真机集成测试。以下命令可在源码目录按需单独运行。

```bash
# 离线单元测试 + 34 工具端到端 Mock 集成测试（GitHub Actions CI 默认覆盖 Python 3.10-3.14）
pytest tests/unit tests/integration_mock -v

# 本机 COMSOL 6.4 真机端到端求解测试（传热、固体、静电、热力耦合、非等温流、多研究选解）
pytest -m live_comsol tests/integration_live -v

# 四物理场数值验证矩阵（在新目录保存解析对照、MCP 记录、节点 CSV 与代表性模型）
python examples/05_live_verification_matrix.py --output-dir outputs/live-verification
```

矩阵保留悬臂梁粗网格对照，并逐项报告是否达到容差。任一工况超差时，脚本返回非零退出码。可用 `--case` 在新会话中复跑指定工况。

</details>

<a name="支持的多物理场场景示例"></a>

<details>
<summary>更多 Python 与 SciPy 数值示意图</summary>

以下示意图由 Python 与 SciPy 绘制。COMSOL 实测数据见[真机验证结果](#真机验证结果)。

![多物理场可视化示意：硅芯片 TSV 导热、微电极静电场、微通道层流与压力声学谐振腔](docs/images/multiphysics-showcase.png)

![三维热场与有限元结构模态变形可视化示意](docs/images/multiphysics-3d-modes.png)

</details>

## 社区与引用

如果 comsol-mcp 对你有帮助，欢迎在 [GitHub 仓库](https://github.com/lesong521-cell/COMSOL-MCP)右上角点一下 **Star** ⭐。

[版本发布](https://github.com/lesong521-cell/COMSOL-MCP/releases) · [兼容性反馈](https://github.com/lesong521-cell/COMSOL-MCP/discussions/2) · [贡献指南](CONTRIBUTING.md) · [同类项目调研](docs/research/comsol-projects.zh.md) · [首次发布与验证摘要](https://github.com/lesong521-cell/COMSOL-MCP/discussions/1)

### 生态与第三方收录

[官方 MCP Registry](https://registry.modelcontextprotocol.io/v0.1/servers/io.github.lesong521-cell%2Fcomsol-mcp/versions/latest) · [Glama](https://glama.ai/mcp/servers/lesong521-cell/comsol-mcp) · [getmcpindex](https://getmcpindex.com/s/io-github-lesong521-cell-comsol-mcp) · [MCP Radar](https://mcp.liqiwa.com/s/lesong521-cell--COMSOL-MCP.html) · [TensorBlock（已合并收录）](https://github.com/TensorBlock/awesome-mcp-servers/pull/9304) · [mcprush](https://mcprush.com/lesong521-cell/comsol-mcp)

[M8ven 评估报告](https://m8ven.ai/mcp/lesong521-cell/comsol-mcp)列出了受评的 Git 提交和检查日期。连接前，请核对所用版本，并阅读[安全说明](SECURITY.md)。

[![M8ven Score](https://m8ven.ai/badge/mcp/lesong521-cell-comsol-mcp-px38g8?v=c00f414fdae9e816042861af189addd6)](https://m8ven.ai/mcp/lesong521-cell-comsol-mcp-px38g8?s=readme)
[![Listed on MCP Servers](https://mcpservers.org/badge.svg)](https://mcpservers.org/servers/lesong521-cell/comsol-mcp)

<a href="https://mcprush.com/lesong521-cell/comsol-mcp"><img width="380" height="200" src="https://mcprush.com/badge/comsol-mcp/card.svg" alt="COMSOL MCP server" loading="lazy" /></a>

[mcpcost 独立探测](https://mcpcost.ulehla.dev/s/io.github.lesong521-cell/comsol-mcp)在 PyPI v0.9.0 中通过 stdio 识别到 32 个工具（Claude Opus 5.5 约 23,647 tokens，2026-12-25 实测在线）。

如需在论文中引用，请使用 GitHub 的 **Cite this repository** 或查看 [CITATION.cff](CITATION.cff)。本项目采用 [MIT 许可证](LICENSE)。
