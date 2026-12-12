# Joule heating in a 3D bar with the COMSOL Java API

[JouleHeating.java](JouleHeating.java) is a standalone numerical reference for comparing a COMSOL batch run with an MCP run. It needs a licensed COMSOL installation with Electric Currents, Heat Transfer in Solids and Electromagnetic Heating available. It runs without Python, MPh or an MCP server.

## Reproduce on Windows

Run PowerShell from the repository root. Set `$bin` to the installation you want to test. Use the compiler and batch launcher from the same version. Each run gets a fresh directory so a failed compile cannot reuse a previous class or log.

```powershell
$bin = 'C:\Program Files\COMSOL\COMSOL64\Multiphysics\bin\win64'
$job = New-Item -ItemType Directory -Path ("outputs/java-" + [guid]::NewGuid().ToString('N'))
Copy-Item -LiteralPath examples/java/JouleHeating.java -Destination $job.FullName
Push-Location -LiteralPath $job.FullName
try {
    & "$bin\comsolcompile.exe" -np 2 JouleHeating.java
    if ($LASTEXITCODE -ne 0 -or !(Test-Path JouleHeating.class)) { throw 'Compile failed' }
    & "$bin\comsolbatch.exe" -np 2 -inputfile JouleHeating.class -outputfile solved.mph 2>&1 |
        Tee-Object -FilePath console.txt
    if ($LASTEXITCODE -ne 0 -or (Get-Content console.txt) -notcontains 'JOULE_HEATING_PASS') {
        throw "Joule heating check failed. Inspect $($job.FullName)\console.txt"
    }
    Get-ChildItem -Filter '*.mph' | Select-Object FullName
} finally {
    Pop-Location
}
```

Look for `JOULE_HEATING_PASS` after all three checks. COMSOL 6.4.0.293 wrote `solved_JouleHeating.mph` and returned exit code 0 even when a check threw an exception in the control run. The success line distinguishes the two outcomes.

## What the check measures

A homogeneous bar of length `L = 0.1 m` and square cross section `w = 0.02 m` carries a DC current. The two end faces are held at 0 V and 2 V respectively, both at 300 K. All four side faces are electrically and thermally insulated. The source comes from the `ElectromagneticHeating` coupling between `ec` and `ht`. Conductivity is constant, so the coupling is one-way.

With electrical conductivity `σ = 1000 S/m` and thermal conductivity `k = 10 W/(m·K)`, the uniform heat source is `q = σ (Vapp/L)²`. The steady temperature profile satisfies `T(x) − Tend = q x (L − x) / (2k)`. The script interpolates at the geometric center and integrates `ec.Qh` over the entire volume. The center check uses the temperature **rise** to avoid diluting the relative error with the 300 K baseline.

| Quantity | Analytical value | Java batch result | Relative error | Limit |
| --- | ---: | ---: | ---: | ---: |
| Center rise, qL²/(8k) | 50 K | 49.96628140 K | 0.06744% | 0.5% |
| Center heat source, q | 400000 W/m³ | 399948.8003 W/m³ | 0.01280% | 0.1% |
| Total power, qLw² | 16 W | 15.99795207 W | 0.01280% | 0.1% |

Measured on Windows with COMSOL 6.4.0.293, two cores, stationary study, automatic mesh size 4 and 1,131 volume elements. In a separate copy, adding `heating.active(false);` immediately after `heating.selection().all();` produced a center rise of −0.0004384 K and correctly failed the first check. The model retained both physics interfaces in this control. Versions 6.1–6.3 remain unverified for this example.

## 中文说明

该示例直接使用 COMSOL Java API 建模、求解并校验，可独立复核 Python/MCP 端的稳态电热算例。请在仓库根目录运行上方 PowerShell 命令，先将 `$bin` 改为目标版本的安装目录。每次运行都会创建独立目录，保留模型和日志。

电导率恒定，电流产生的焦耳热传入固体传热接口。程序检查几何中心温升、中心体热源与体积分总功率。Windows 上 COMSOL 6.4.0.293 两核实测三项均通过。单独禁用耦合后，两个物理场仍然存在，中心温升降至接近零，校验按预期失败。请以日志中出现 `JOULE_HEATING_PASS` 为数值校验通过的标志。6.1–6.3 尚未实测该算例。

[COMSOL Java compilation](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_ref_running.38.09.html) · [Batch launch](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_api_intro.46.11.html) · [Point interpolation](https://doc.comsol.com/6.4/doc/com.comsol.help.comsol/comsol_api_results.52.082.html)
