# COMSOL 开源项目调研与工程取舍

2026-12-12 · 调研起点为 [COMSOL-MCP e9b68d8](https://github.com/lesong521-cell/COMSOL-MCP/commit/e9b68d853a2875d722971540d51d8065b0fc3e93)。从 [GitHub 仓库搜索](https://api.github.com/search/repositories?q=comsol+in:name,description+stars:%3E25&sort=stars&order=desc&per_page=80) 中选取与自动化、接口校验或数值验证相关的项目，比较 README 和关键实现。星数和最近推送为查询时快照，日期为 2026 年 UTC 时间。未对第三方项目逐一做本地求解评测。

## 优先解决什么

一位用户有两套 COMSOL 安装，需要知道工具调起了哪一版。另一位用户同时建了电流和传热，需要知道电功率是否真正进入了温度方程。前者需要明确选版及运行时核验，后者需要能被反例推翻的数值判据。两项都能直接改善现有 18 个 MCP 工具的使用体验。

| 参考项目 | ★ · 最近推送 · 许可 | 面向的问题 | 本项目的取舍 |
| --- | --- | --- | --- |
| [wjc9011/COMSOL_Multiphysics_MCP](https://github.com/wjc9011/COMSOL_Multiphysics_MCP/blob/4cc1185d3a4612ce07e50f3d05b5ef1e31be14f7/README_CN.md) | 1,075 · 12-07 · MIT | 多学科建模工具、按版本记录接口与特征创建 | 用 `comsol://api/capabilities` 区分节点创建、对照求解和解析验证。保留原有工具名，减少客户端迁移 |
| [MPh](https://github.com/MPh-py/MPh/blob/main/mph/session.py#L33-L77) | 618 · 08-30 · MIT | 通过 Python 调用 COMSOL Java API，管理客户端与安装版本 | 显式选版，校验安装名和 Java 返回的主次版本，保留回放版本和核数。切换版本要用新进程 |
| [折流板管壳式换热器](https://github.com/fraisasghar/CAD-and-Simulation-of-Baffled-Shell-and-Tube-Heat-Exchanger) | 189 · 11-19 · MIT | 非等温流、换热器建模与能量收支核算 | Java 直接体积分功率，MCP 检查每个节点与解析解，另做静止和流动对照 |
| [777gegewu/comsol-mcp](https://github.com/777gegewu/comsol-mcp) | 128 · 05-13 · MIT | 通过 Java Shell 与 Windows 桌面中打开的模型交互 | 保留已有 Server 附着模式，先查版本。导出 Java 到新文件，保留源模型和已有同名文件 |
| [sim-plugin-comsol](https://github.com/svd-ai-lab/sim-plugin-comsol) | 76 · 10-19 · Apache-2.0 | 分离离线检查、实时会话与 Java 批处理。原库已归档，后续见 [sim-cli](https://github.com/svd-ai-lab/sim-cli/tree/main/plugins/comsol) | 提供无 Python 的 [Java 批处理例程](../../examples/java/README.md)，与 MCP 路径独立复核 |
| [dsh-comsol](https://github.com/wzmstudio/dsh-comsol) | 28 · 12-09 · MIT | Windows 6.1 的安装发现和进程调度 | 补充低版本对照。复用 MPh 探测，缺安装明确失败，避免写死路径 |

## 与高星 COMSOL MCP 服务的差距

按上表的 GitHub 快照，[wjc9011](https://github.com/wjc9011/COMSOL_Multiphysics_MCP/tree/4cc1185d3a4612ce07e50f3d05b5ef1e31be14f7) 在 COMSOL 专用项目中居首。该项目 README 列出 100 多个工具，覆盖[电化学接口与特征](https://github.com/wjc9011/COMSOL_Multiphysics_MCP/blob/4cc1185d3a4612ce07e50f3d05b5ef1e31be14f7/src/tools/electrochemistry.py)、[多种 PDE](https://github.com/wjc9011/COMSOL_Multiphysics_MCP/blob/4cc1185d3a4612ce07e50f3d05b5ef1e31be14f7/src/tools/physics.py)、[模型差异比较](https://github.com/wjc9011/COMSOL_Multiphysics_MCP/blob/4cc1185d3a4612ce07e50f3d05b5ef1e31be14f7/src/tools/audit.py)和[扫参结果提取](https://github.com/wjc9011/COMSOL_Multiphysics_MCP/blob/4cc1185d3a4612ce07e50f3d05b5ef1e31be14f7/src/tools/results.py)。本项目的 18 个工具覆盖通用流程，电化学专用配置、已有模型的深度检查和外层扫参取值仍有差距。

当前项目的重点是让用户先用 Mock 走通流程，再用实机结果和公开阈值复核。新增的[多研究与分区端面验证](../verification/field-results.md#中文说明)展示了两种会影响结论的错误。一次求解成功后仍可能取到旧研究的解，也可能只给部分端面施加热源。两项目尚未在相同模型、网格、求解器和容差下做对照，不能用工具数量或星数推断数值精度。

## 为什么保留 Python

Python 负责编排、MCP 协议和离线测试。COMSOL 求解器执行有限元计算。增加 Java 是为了能从模型直接导出源文件、独立编译和比较批处理结果。可选的 JavaScript 工具把节点 CSV 生成为矢量图。服务端与普通用户都无需为此安装 Node.js。没有用这次试验推断重写语言能提高求解速度。

Consensus 检索到的两项工作也提供了设计依据。Mudur 等的 FEABench 以 COMSOL 操作和定量问题评估智能体，区分 API 调用能否执行与答案是否正确 [[1]](https://consensus.app/papers/mudur-cui-feabench-evaluating-language-models-on/w:aeb74085-0d32-4dc3-95b2-7a2e72f45632/)。这是 2025 年预印本，另有[开源评测代码](https://github.com/google/feabench)。Wei 与 Cao 在 Ground Water 发表的 CPqPy 用 Python 协调 COMSOL 和 PHREEQC，并通过两个反应运移案例验证 [[9]](https://consensus.app/papers/wei-cao-a-comsol‐phreeqc-coupled-python-framework-for/w:b4320b7d-ebd9-462c-a39e-4a863c789416/)。两项研究为架构与验收设计提供参考，项目实测数据见[验证记录](../verification/multiphysics.md#中文说明)。

## 版本依据与剩余验证

[6.1](https://doc.comsol.com/6.1/doc/com.comsol.help.comsol/COMSOL_ProgrammingReferenceManual.pdf#page=145)、[6.2](https://doc.comsol.com/6.2/doc/com.comsol.help.comsol/COMSOL_ProgrammingReferenceManual.pdf#page=153)、[6.3](https://doc.comsol.com/6.3/doc/com.comsol.help.comsol/comsol_api_general.47.44.html) 和 [6.4](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_api_general.47.44.html) 均有通用多物理场 API。[MPh 启动规则](https://mph.readthedocs.io/en/stable/api/mph.start.html)说明同一进程会复用首个客户端。模型树的激活状态也可能被[研究步设置](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_api_solver.51.59.html)覆盖。

下一步依次收集 6.1、6.2、6.3 的真实工作站记录。每个版本保存完整构建号、模块、操作系统、示例 08 的 CSV 和热膨胀回归结果。声固耦合需要有公共界面的流体域与固体域，并应增加频响或模态基准。仅在具备这些证据后提升可用性声明。
