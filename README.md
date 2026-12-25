# Avizo CT Pore Flow

批量处理圆柱岩芯 CT 重建数据，计算可分辨孔隙率、检查轴向贯通，并生成可在 Avizo 中复核的工程。Python 可独立完成分割和三列 CSV 导出。Avizo 负责原生测量与三维显示，XLabSuite 可对选定的局部通道求解单相流动。

## 用合成数据试跑

建议使用 64 位 Python 3.11 或更高版本。以下命令在仓库根目录的 PowerShell 中执行，无需真实 CT 或 Avizo 许可证。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe ctflow.py demo runs/demo
Get-Content runs/demo/results/summary.csv -Encoding UTF8
```

示例生成两个同名的 65 × 65 × 40 体数据。直孔有 1,000 个体素，封闭孔有 600 个体素。输出文件为带 UTF-8 BOM 的 CSV。

| 文件名 | 孔隙率 | 渗流情况 |
| --- | ---: | --- |
| through_Recon/FdkRecon-ushort-65x65x40.raw | 1.019160% | Z向贯通（1个贯通域，未求整样渗透率） |
| closed_Recon/FdkRecon-ushort-65x65x40.raw | 0.611496% | 分析区Z向未见贯通（不代表实测渗透率为零） |

**结果的适用范围**　孔隙率表示选区内满足灰度判据的体积分数。渗流情况表示是否有同一六邻域连通域接触两个 Z 端面。未解析的细孔喉、部分容积效应和低密度物相都可能影响判定。局部切块的渗透率不能外推到整根岩芯。

## 处理真实重建数据

1. 输入为无头、小端、无符号 16 位 RAW，X 变化最快，等距体素，岩芯轴线近似平行 Z。扫描一级子目录，名称以 `_Recon` 结尾，大小写不限。同目录有多个 RAW 时分别登记。

   ```powershell
   $py = ".\.venv\Scripts\python.exe"
   & $py ctflow.py scan "E:\CT_INPUT" runs/scans.json
   ```

2. 在本机编辑 `runs/scans.json`。检查每个文件的尺寸、体素边长和截面，填入圆柱选区。下例中的路径相对清单文件所在目录，实际扫描默认写入绝对路径。

   ```json
   [
     {
       "raw": "demo/through_Recon/FdkRecon-ushort-65x65x40.raw",
       "xyz": [65, 65, 40],
       "mm": 0.04,
       "roi": [32, 32, 28, 0, 40],
       "air": 0,
       "levels": [0.5, 0.4, 0.6, 0.7]
     }
   ]
   ```

   - `xyz` 按 X、Y、Z 排列。`mm` 是体素边长，单位 mm。仅在尺寸匹配时读取同目录 `Reconstruct.txt` 的 `VoxelDis`，请核实原文件单位。缺失或冲突时保留空值。
   - `roi` 依次是圆心 X、圆心 Y、半径、起始层、终止层。采用零基索引，不包含终止层。半径至少 16 像素。检查端部、边缘和偏心，确保所选各层的圆盘均位于试样内。
   - `air` 是空气灰度基准。`levels` 的首值用于汇总，其余值用于敏感性分析。默认中点判据需要按物相和实测资料校准。

3. 运行分析。每次指定一个新目录，保护已有结果。对大体积 CT，先读[分块、内存与 C++ 加速说明](docs/processing.md)。

   ```powershell
   & $py ctflow.py run runs/scans.json runs/batch --local
   & $py avizo-ct-pore-flow/scripts/review.py runs/batch/job001
   ```

   `--local` 可省略。它只在主选区未贯通且存在合适孔隙时准备局部切块。此命令不会自行启动 Avizo。完成后查看 `runs/batch/summary.csv`。若要从完整结果重新导出，可运行 `& $py ctflow.py export runs/batch runs/export.csv`。

## 在 Avizo 中复核

在空白实例打开 `Measure.hx` 批量测量，或打开单个任务的 `Analyze.hx` 查看三维模型。大体积任务的工程位于 `S1`、`S2` 等分段目录。需要局部模拟时，核实 `local.json` 后在空白实例运行 `LocalFlow.hx` 或批量 `Solver.hx`。完成后重新运行 `review.py`，核查原生表和流场。

单样本模块流程已在 Windows 的 Avizo 3D 2022.2 使用。其他版本需核对模块名、端口和导出格式。自动测试不启动商业软件。详见[计算方法与复核](docs/processing.md)。

## 作为 Codex Skill 使用

仓库内 [avizo-ct-pore-flow](avizo-ct-pore-flow/SKILL.md) 是独立的单样本技能目录，包含说明、Python 脚本和 Avizo 模板。将该目录复制到 Codex 的 skills 目录即可。已有同名技能时先比较版本。使用 Skydive 操作窗口需要本机已启用相应的 Computer Use 功能。批量命令入口保留在仓库根目录。

## 测试与数据管理

```powershell
python -m unittest discover -s tests -v
```

[GitHub Actions](.github/workflows/test.yml) 配置了 Windows 和 Linux 的合成测试。仓库仅包含源码和模板。将原始数据放在仓库外，将清单、结果和图表写入被忽略的 `runs/`。分享前检查暂存文件，特别是可能包含绝对路径的配置与 Avizo 日志。

项目不附带 Avizo、XLabSuite、授权文件或真实试样数据。
