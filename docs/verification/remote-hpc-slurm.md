# Remote Linux HPC / Slurm & Zero-Local-COMSOL Verification (`--backend batch`)

[中文说明](#中文说明)

[Windows results](remote-hpc-summary.json) · [Reproduction script](../../examples/16_remote_hpc_batch_verify.py)

[v0.8.0 Windows rerun, 2026-12-15](remote-hpc-080.json) · All four checks passed again. The center rise was 49.999896 K and power was 15.999997 W. Both source hashes matched. Ports and file hashes below refer to the first run and can vary between runs.

## Why this exists

Many researchers run AI coding clients (Codex CLI, Claude Code, Cursor) on a local laptop **without a local COMSOL Multiphysics installation**, while COMSOL runs on a remote Linux HPC cluster (`x86_64` / `glnxa64`, e.g., **COMSOL 6.4 Build 429** + **Temurin OpenJDK 21.0.11** + **Slurm**).

Previously, SSH-only workflows could read partial `.mph` metadata, but AI agents could not reliably **add or update materials and excitations**, **solve on compute nodes**, or **attach `ModelUtil.connect()`** to `comsol mphserver` under Slurm (where unseeded `-prefsdir` sessions hang on interactive auth or exit under `-login never`).

`comsol-mcp` provides:
1. **Deep zero-license `.mph` inspection** (`mph_inspector.py` & SSH `unzip -p` remote extraction): parses `modelinfo.xml` and `dmodel.xml` into parameters (with values/descriptions), materials (with property groups), physics interfaces, excitations/BCs, multiphysics couplings, meshes, studies, and solutions without booting a JVM.
2. **Pure COMSOL 6.4 Java API `BatchBackend` (`--backend batch`)**: generates compilable COMSOL 6.4 Java jobs (`java_codegen.py`), executes them locally (`LocalBatchRunner`), directly over SSH (`SshBatchRunner`), or via Slurm (`SlurmSshBatchRunner`: `sbatch`/`srun`/`squeue`/`sacct`) using `comsol compile` + `comsol batch -np N -nosave`, or against a running server via OpenJDK `ModelUtil.connect()`.
3. **Windows-tested `comsol mphserver` headless auth fix**: `-silent -login auto -port 0 -portfile <file> -multi on -autosave off -np <N> -prefsdir <dir>` auto-seeds `login.properties` and writes `<portfile>` without hanging, and generated `client-server` Java jobs call `System.exit(exitCode)` after `ModelUtil.disconnect()` so COMSOL's non-daemon client threads do not block process exit.

---

## Live Verification Summary (COMSOL 6.4.0.293)

Reproduced with `python examples/16_remote_hpc_batch_verify.py --live --output-dir outputs/verify16_remote_hpc` and `pytest -m live_comsol tests/integration_live/test_batch_and_mphserver_live.py -v`:

| Proof | What was verified | Key measured result | Status |
| --- | --- | --- | --- |
| **1. Deep offline `.mph` inspection** | Zero-JVM `dmodel.xml` parse of `capacitive_position_sensor.mph` (COMSOL 6.4.0.257) | Extracted `L = 2[cm]`, `Nylon` & `Copper` property groups, `gnd1(Ground)`, `term1..5(Terminal)`, `term6(DomainTerminal)` | **PASS** |
| **2. Pure Java `BatchBackend` build & solve** | 3D Joule Heating (`100x20x20 mm`, `2 V`, `-np 4`, `comsolcompile` + `comsolbatch -nosave`) | Center rise **49.9999 K** vs `50.0 K` (`2.08e-6` rel err); Total power **16.0000 W** vs `16.0 W` (`2.05e-7` rel err); `reload_verified=True`; CSV/PNG/Java exported | **PASS** |
| **3. Open `.mph` -> add material & edit excitation -> save NEW `.mph`** | Opened `baseline_1v.mph`, added `mat_new` + updated `pot1` (`2 V`), solved, saved `edited_2v.mph`, reloaded from disk | `source_sha256` unchanged (`99bf9eb2...`); `edited_2v.mph` (`13b4b50f...`) reload-verified with center rise **49.9999 K** | **PASS** |
| **4. Headless `comsol mphserver` + `ModelUtil.connect()`** | Launched `comsolmphserver` on empty `-prefsdir` with `-silent -login auto -port 0 -portfile ...`; connected via `java_exec_mode="client-server"` | `login.properties` auto-seeded, port `60852` written to portfile, `reload_verified=True`, `source_unchanged=True`, center rise **49.9999 K** | **PASS** |

> **Scope note**: Live COMSOL binaries executed on **COMSOL 6.4.0.293 (Windows)**. Remote Linux `glnxa64` SSH + Slurm (`sbatch`/`srun`/`squeue`/`sacct`) command generation, polling, sentinel enforcement, and remote `unzip -p` XML inspection are verified in unit tests (`tests/unit/test_remote_hpc_batch.py`) against mocked SSH/Slurm subprocesses.

---

## Linux `glnxa64` + Slurm Setup (1 Node, 1 Task, 4 CPUs, `-np 4`)

### 1. One-Command Profile Generation (`comsol-mcp hpc init`)

Generate a reusable TOML profile and print copy-paste Codex CLI / Claude Code / Cursor registration commands:

```bash
comsol-mcp hpc init \
  --ssh-target user@hpc-login \
  --remote-workdir /scratch/user/comsol_mcp \
  --remote-comsol-bin /opt/comsol64/multiphysics/bin/glnxa64/comsol \
  --remote-setup-cmd "module load comsol/6.4" \
  --scheduler slurm \
  --slurm-partition compute \
  --slurm-cpus-per-task 4 \
  --output ~/.comsol-mcp/hpc.toml \
  --check
```

Then register with Codex CLI (`~/.codex/config.toml`) or `codex mcp add comsol-hpc -- comsol-mcp serve --config ~/.comsol-mcp/hpc.toml`:

```toml
[mcp_servers.comsol-hpc]
command = "comsol-mcp"
args = ["serve", "--config", "~/.comsol-mcp/hpc.toml"]
```

Or pass flags directly without a config file:

```toml
[mcp_servers.comsol-hpc]
command = "comsol-mcp"
args = [
  "serve",
  "--backend", "batch",
  "--batch-transport", "ssh",
  "--ssh-target", "user@hpc-login",
  "--remote-workdir", "/scratch/user/comsol_mcp",
  "--remote-comsol-bin", "/opt/comsol64/multiphysics/bin/glnxa64/comsol",
  "--scheduler", "slurm",
  "--slurm-mode", "sbatch",
  "--slurm-nodes", "1",
  "--slurm-ntasks", "1",
  "--slurm-cpus-per-task", "4",
  "--slurm-time", "01:00:00",
]
```

> **Mode A vs Mode B tip**:
> - **Mode A (`--backend batch --scheduler slurm`)**: Best for zero cluster Python installation and single-shot or multi-field coalesced batch solves (`BatchPost`, incremental `.mph` checkpoints, auto-staged local/remote `.mph` open/save, and `upload_mph`/`download_mph`). On Linux/macOS/WSL2, add `ssh_multiplex = true` to reuse one SSH socket.
> - **Mode B (Interactive `mphserver` / `mcp-http` + single `ssh -L` tunnel)**: Best for Windows OpenSSH (which lacks `ControlMaster`), 2FA/Duo clusters, or long interactive sessions with many small edits. Generate the script via `comsol-mcp hpc slurm-script --mode mphserver` (or `--mode mcp-http`, which writes a mode-`0600` `.token` file), submit once, and tunnel the port locally.

Test connectivity before launching Codex:

```bash
comsol-mcp hpc doctor --ssh-target user@hpc-login --remote-workdir /scratch/user/comsol_mcp --scheduler slurm
```

### 2. Generate ready-to-submit Slurm scripts & OpenJDK probe

```bash
# Batch compile + solve sbatch script (-np 4, -nosave, isolated -prefsdir security permissions)
comsol-mcp hpc slurm-script --mode batch --slurm-cpus-per-task 4 --slurm-partition compute

# Headless comsol mphserver script (fixes interactive auth timeout & writes -portfile)
comsol-mcp hpc slurm-script --mode mphserver --slurm-cpus-per-task 4 --slurm-partition compute

# Standalone OpenJDK ModelUtil.connect() probe (.java)
comsol-mcp hpc probe-java --loaded-from /scratch/user/in.mph --output-mph /scratch/user/out.mph --output Probe.java
```

---

<a id="中文说明"></a>

## 中文说明：远程 Linux 超算 / Slurm 集群与本地零 COMSOL 支持（`--backend batch`）

### 背景与解决的问题

许多科研人员在本地电脑上运行 Codex CLI / Claude Code / Cursor，**本地并没有安装 COMSOL**，而 **COMSOL Multiphysics 6.4（如 Linux `x86_64` / `glnxa64` 平台 `6.4.0.429` + Temurin OpenJDK `21.0.11` + Slurm 调度系统）** 部署在远程超算上。

此前通过普通 SSH 只能读取部分 `.mph` 信息，AI 无法在无本地 COMSOL 的情况下自动**施加材料、修改激励/边界条件、提交 Slurm 求解并重载核验**；同时直接在 Slurm 中启动 `comsol mphserver` 容易因缺少 `login.properties` 陷入交互认证等待超时，导致 `-portfile` 无法生成。

`comsol-mcp` 现已完整打通该链路：
1. **零许可证深度 `.mph` 解析（`mph_inspector.py`）**：直接解析 `.mph` 压缩包内的 `modelinfo.xml` 与 `dmodel.xml`（在 SSH 模式下通过远端 `unzip -p` 流式提取，无需下载大体积二进制结果），完整读取全局参数及表达式、材料属性组、物理场及激励/边界条件、多物理场耦合、网格、研究与解集。
2. **纯 Java API `BatchBackend`（`--backend batch`）**：通过 `java_codegen.py` 生成标准 COMSOL 6.4 Java 代码，经由 `LocalBatchRunner`、`SshBatchRunner` 或 `SlurmSshBatchRunner`（`sbatch`/`srun`/`squeue`/`sacct`）调用 `comsol compile` + `comsol batch -np 4 -nosave` 执行，并在每步 `model.save()` / `study_solve()` 后执行**磁盘重载核验（`ModelUtil.remove` + `ModelUtil.load`）** 与 **源文件 SHA-256 完整性校验**。同时通过每任务独立的 `-prefsdir` 放开临时作业目录的文件读写权限，不改动用户真实 `~/.comsol` 配置。
3. **无头 `comsol mphserver` 认证超时根因与实测修复**：
   - 在空 `-prefsdir` 环境下，`-login never` 会直接报错退出（`"找不到登录信息"` / `"Login information not found"`）；若不加 `-silent -login auto`，则会卡在交互式终端输入密码直到超时。
   - **实测通过方案**：使用 `-silent -login auto -port 0 -portfile "$PORTFILE" -multi on -autosave off -np 4 -prefsdir "$PREFSDIR"` 自动生成 `login.properties` 并写出监听端口文件；独立 Java 客户端在 `ModelUtil.disconnect()` 后调用 `System.exit(exitCode)`，防止 COMSOL 客户端非守护线程阻塞 JVM 退出。

### COMSOL 6.4.0.293 实测验证结果

通过 `python examples/16_remote_hpc_batch_verify.py --live --output-dir outputs/verify16_remote_hpc` 与 `pytest -m live_comsol tests/integration_live/test_batch_and_mphserver_live.py -v` 完成 4 项真机实证：

1. **证明 1（零 JVM 深度读取 `.mph` 材料与激励）**：离线解析 COMSOL 6.4.0.257 自带 `capacitive_position_sensor.mph`，成功提取参数 `L=2[cm]`、材料 `Nylon` 与 `Copper` 属性组，以及全部激励节点 `gnd1(Ground)`、`term1`–`term5(Terminal)`、`term6(DomainTerminal)`。
2. **证明 2（纯 Java `BatchBackend` 从零建模与 4 核求解）**：以 `-np 4` 构建并求解 3D 焦耳热模型（`100×20×20 mm`，`2 V`），中心温升 **49.9999 K**（解析解 `50.0 K`，相对误差 `2.08×10⁻⁶`），体积分总功率 **16.0000 W**（解析解 `16.0 W`，相对误差 `2.05×10⁻⁷`），自动完成磁盘重载校验并导出 CSV、PNG 与独立 Java 源码。
3. **证明 3（打开已有 `.mph` → 自动新增材料与修改激励 → 另存新 `.mph` → 重载校验）**：打开 `baseline_1v.mph`（初始 SHA-256 `99bf9eb2b9af7fc852e6f55501700dbe4baae10bc2044321a2b2b4d0fcb828fa`），自动调整参数、新增材料 `mat_new`、更新电极激励 `pot1` 至 `2 [V]` 并求解，另存为 `edited_2v.mph`（SHA-256 `13b4b50f02e2aa314e4b898928491513ade08495613ac4887e41c65a6297da4b`）。重新打开核验：`reload_verified=True`，中心温升 `49.9999 K`，且源文件 SHA-256 完全未变。
4. **证明 4（空 `-prefsdir` 无头 `comsol mphserver` + `ModelUtil.connect()`）**：在空 `-prefsdir` 下启动无头 `comsolmphserver`，自动生成 `login.properties` 并写入端口 `60852`；随后通过 `java_exec_mode="client-server"`（`ModelUtil.connect()`）打开 `.mph`、改材料与激励并另存重载，中心温升 `49.9999 K`，源文件校验值不变，客户端与服务端均正常退出。

> 注：以上 4 项真机计算与无头 `mphserver` 验证在本地 **COMSOL 6.4.0.293 (Windows)** 上完成；Linux `glnxa64` 下的 SSH / SCP / Slurm（`sbatch`/`srun`/`squeue`/`sacct`）调度器链路已在 `tests/unit/test_remote_hpc_batch.py` 中通过命令构建、轮询状态机、守卫哨兵和输入注入防御单测覆盖。

### 一键初始化超算配置（`comsol-mcp hpc init`）与模式选择建议

```bash
comsol-mcp hpc init \
  --ssh-target user@hpc-login \
  --remote-workdir /scratch/user/comsol_mcp \
  --remote-setup-cmd "module load comsol/6.4" \
  --scheduler slurm --slurm-partition compute --slurm-cpus-per-task 4 \
  --output ~/.comsol-mcp/hpc.toml --check
```

- **模式 A（`--backend batch --scheduler slurm`）**：超算端无需安装任何 Python 包；现已支持增量检查点（二次调参求解不再重放历史求解）、`boundary_inspect` 复用 `geom_build` 边界目录、多表达式 `BatchPost` 合并导出/积分，以及本地与远端 `.mph` 自动双向传输（`model_manage` 支持 `upload_mph` / `download_mph` / `local:` 路径）。Linux/macOS/WSL2 可开启 `ssh_multiplex = true`。
- **模式 B（无头 `mphserver` / `mcp-http` + 单条 `ssh -L` 隧道）**：若集群开启 **2FA/Duo 动态口令**、本地为 **Windows 原生 OpenSSH**（不支持 `ControlMaster`），或需要进行高频交互式多步建模，建议用 `comsol-mcp hpc slurm-script --mode mphserver`（或 `--mode mcp-http`，自动生成 `0600` 权限的 `.token` 文件）申请一个长驻计算节点会话后通过单条 SSH 隧道直连。


### Connecting through a login node / 经登录节点连接

**A · Key-based SSH / 免密 SSH**  Run `comsol-mcp serve --config hpc.toml` locally. Use a private, absolute remote directory. Set `workspace_dir` to restrict local files. Use trusted models, profiles and Java jobs only. Job-specific COMSOL preferences grant file access with the cluster user's permissions. Path checks do not replace OS isolation.

把本地文件传给 `model_manage(action="inspect_file", path="local:input.mph")` 会读取并上传，后续用返回的 `remote_staged_path` 打开即可避免重复上传。修改材料或激励后先预检、求解，再用 `model_manage(action="save", model_id=..., path="local:result.mph")` 拉回新文件。检查 `reload_verified`、`source_unchanged` 和求解数据集。仅保存未重算的改动不代表已有有效解。

**B · 2FA / Windows OpenSSH**  Install `comsol-mcp[comsol]` on the cluster with access to COMSOL. Generate the script locally and submit it from a private directory on the cluster. This route requires SSH access to the allocated node via the login node.

```bash
comsol-mcp hpc slurm-script --mode mcp-http --output mcp.sbatch
scp mcp.sbatch user@login:~/mcp.sbatch
ssh user@login 'mkdir -p -m 700 ~/cmcp && cd ~/cmcp && sbatch ~/mcp.sbatch'
# Replace NODE with the allocated hostname from the job log.
ssh -N -J user@login -L 8000:127.0.0.1:8000 user@NODE
```

Copy the printed token file with SCP to private storage. Set the client's Bearer credential for `http://127.0.0.1:8000/mcp`. Never paste it into chat or logs. End the allocation with `scancel JOB` on the login node.

本地没有 COMSOL 时请选择 `mcp-http`，在集群安装带 comsol 依赖的服务并加载所需模块。单独的 `mphserver` 需要另有 COMSOL 客户端。若禁止 SSH 进入计算节点，请使用站点批准的转发方式。按日志所示路径用 SCP 取回令牌并妥善保管。结束后取消作业并删除令牌。

Temporary jobs and superseded checkpoints are removed by default. Later jobs retry cleanup of retired directories older than 24 hours. Active checkpoints, user uploads and saved models are excluded. Use `--slurm-srun-steps` only if required by the site. Mock job counts describe generated submissions, not measured queue times.
