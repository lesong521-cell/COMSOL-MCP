# Wave optics · dielectric film

[中文说明](#中文说明) · [MCP client](../../examples/11_wave_optics.py) · [All nine results](wave-optics.csv)

A plane wave hits a 200 nm dielectric film at normal incidence. At 600 nm the optical thickness equals half a vacuum wavelength, so the reflections cancel. The solver gave **R = 1.05 × 10⁻⁷** there and **R = 0.14809** at 400 nm. Dots show the COMSOL results and lines show the lossless Airy formula.

![Reflectance and transmittance versus vacuum wavelength](../images/wave-optics.svg)

## Reproduce

From the current source checkout, use a new output directory. Example 11 and the optical material keys were added after 0.5.0. Live mode requires a licensed Wave Optics interface.

```bash
python -m pip install -e ".[comsol]"
comsol-mcp doctor --comsol-version 6.4 --check-live
python examples/11_wave_optics.py --live --comsol-version 6.4 --output-dir outputs/film
```

The client starts a two-core MCP stdio server, builds the model from scratch and checks domain and face counts before solving. It writes `summary.csv`, real and imaginary electric field CSVs, `server.log`, a Python replay script and the solved `wave_optics.mph`. A failed numerical check returns a nonzero exit code. For a license-free smoke test, use `python -m pip install -e .` and omit `--live`. Mock runs one synthetic frame marked `MOCK_ONLY` and skips the comparisons and model save.

## Model and checks

- Windows, COMSOL 6.4.0.293, MPh 1.4.0, Python 3.12.14, client-server, 2026-12-12. Both the replay and the reopened model reproduced all nine frequencies and agreed with the CSV values of R and T within 10⁻⁶.
- Along x, the three layers are 150 nm vacuum, 200 nm film and 150 nm vacuum. The cross section is 80 × 80 nm. Set `RefractiveIndex.n` to 1, 1.5 and 1 respectively and `RefractiveIndex.ki` to 0. Material selections use a vacuum background and a named film override.
- Use `ElectromagneticWavesFrequencyDomain` with tag `ewfd`. A y-polarized 1 V/m wave enters at x = 0. Both ends use `Scattering`, with excitation only at the inlet. Electric and magnetic symmetry on the y and z faces respectively reproduce a laterally uniform plane wave. See the [COMSOL Wave Optics guide on scattering boundaries](https://doc.comsol.com/6.4/doc/com.comsol.help.woptics/WaveOpticsModuleUsersGuide.pdf#page=163).
- The mesh has 6,249 tetrahedra with requested sizes of 2–20 nm. One frequency study uses `c_const/λ` for λ = 800 to 400 nm in −50 nm steps. Solution indices 1–9 follow increasing frequency. Each complex field has 31,208 exported sample rows.
- Recombine `real(ewfd.Ey)` and `imag(ewfd.Ey)` at matching coordinates. With E normalized by the incident amplitude, estimate R by averaging |E − 1|² at the inlet and T by averaging |E|² at the exit. These are independent sample means for a single plane wave in equal exterior media. Nonuniform beams, higher modes or different exterior impedances require a different power calculation.

For film thickness d, index n and vacuum wavelength λ, the reference sums repeated internal reflections.

```text
ρ = ((n − 1)/(n + 1))²
q = 4ρ sin²(2πnd/λ)
R_ref = q / ((1 − ρ)² + q)
T_ref = 1 − R_ref
```

| Absolute check | Limit | Largest observed | Wavelength |
| --- | ---: | ---: | ---: |
| max(ΔR, ΔT) against reference | 0.002 | 0.00081601 | 400 nm |
| Distance of R + T from 1 | 0.002 | 0.00097643 | 400 nm |

All nine passed. The raw **T = 1.000429 at 600 nm** is a small numerical overshoot. Values are neither clipped nor renormalized. This benchmark assumes constant index, no absorption and normal incidence. It does not establish accuracy for measured coatings, ray tracing or other COMSOL releases.

## 中文说明

在当前源码目录运行[上面的三条命令](#reproduce)，输出目录需尚未创建。真机需要 Wave Optics 授权。免许可演练可用 `python -m pip install -e .` 安装，再去掉示例命令中的 `--live`。Mock 只跑一帧合成数据，标记为 `MOCK_ONLY`，跳过数值验收和模型保存。

示例通过 MCP 自动建立真空、介质薄膜、真空三个区域，沿 x 方向的厚度依次为 150、200、150 nm。薄膜折射率 1.5，两侧为 1，消光系数均为 0。横截面为 80 × 80 nm，y 面用电对称，z 面用磁对称。沿 +x 方向入射的平面波为 y 偏振，振幅 1 V/m。两端均为散射边界，仅入口施加激励。

Windows 上使用 COMSOL 6.4.0.293 双核求解，网格含 6,249 个四面体。按频率递增顺序，解序号 1–9 对应真空波长 800 至 400 nm，每步减 50 nm。每个波长导出 31,208 行电场采样数据。用同一坐标下的实部与虚部恢复复电场，按入射振幅归一化后，在入口对 |E − 1|² 取平均得到反射率 R，在出口对 |E|² 取平均得到透射率 T。

**9 个波长全部通过**。与上式相比，R 和 T 的最大绝对误差为 0.00081601，能量守恒偏差最大为 0.00097643，均低于 0.002 的限值。600 nm 处恰好满足半波光学厚度条件，反射接近零。原始透射率 1.000429 略高于理论上限，已保留这一数值偏差。重跑导出的脚本、重开求解后的模型，两次复核的 R 和 T 与汇总表均相差不到 10⁻⁶。

结果适用于正入射、无吸收、无色散、两侧介质相同的均匀薄膜。非均匀光束、多模传播或两侧阻抗不同的情况需要另行计算功率。完整电场 CSV、脚本、日志和 `.mph` 由示例在本地生成。
