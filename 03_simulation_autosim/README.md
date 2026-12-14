# 03 · 仿真自动化（AutoSim）

> 把 nTop 建模、几何验收、Fluent 网格、边界设置、求解与结果验收串成一条**可中断、可续跑**的流水线。
> 目标不是「自动点按钮」，是让没有仿真经验的人也能跑出可复现的结果。

**这里放的是完整源码 + 可直接运行的 Windows 便携包**，不是只给架构图。

## 技术栈

| 层 | 用到的东西 |
|---|---|
| 几何 | nTopology 6.1.2 REST API / notebook，STEP/STL 导出 |
| 网格与求解 | Fluent 2025 R2 TUI / Journal，体网格、边界层、CHT |
| 编排 | Python 九阶段状态机、断点续跑、内存守护、多任务并行 |
| 服务 | REST 8765、状态查询、任务提交、结果归档 |
| 打包 | PyInstaller one-dir + C# 引导器，11.2 MB 便携包（Release 资产） |
| 校验 | 12 条几何门 + 12 条数值门，人工卡点只有一处 |

## 图

![九阶段流水线](figures/01_pipeline.png)

## 九个阶段

| # | 阶段 | 做什么 | 失败回到 |
|---|---|---|---|
| 01 | intake | 工况与参数校验 | 直接报错 |
| 02 | build | nTop 隐式建模 | — |
| 03 | ntop_run | 导出 STEP / STL | build |
| 04 | screen | 12 条几何门 | build |
| 05 | review_geom | **唯一人工确认点** | build |
| 06 | export_bv | 流体域提取 | export_bv |
| 07 | fluent_mesh | 体网格 + 边界层 | fluent_mesh |
| 08 | fluent_setup | 材料 / 边界 / 监测 | fluent_setup |
| 09 | fluent_run | CHT 求解 + 验收 | build（几何问题）/ fluent_setup（设置问题） |

## 规模

| 指标 | 数值 |
|---|---|
| 源码 | 58 文件 / 841,842 B / 23 个 `.py` / 7,640 行 |
| 核心文件 | `core/stages.py` 1,290 行、`app/gui.py` 1,065 行 |
| 单次 nTop 重建 | 540 s（打包版冒烟测试 6 s） |
| 便携包 | [Releases · v1.1.0](https://github.com/Limitixy/thermal-cae-lab/releases/download/v1.1.0/AutoSim-1.1.0-portable.zip) 11.2 MB（不入 git） |
| 服务 | REST `127.0.0.1:8765`，8 个端点，可选 token |
| 续跑 | `06_result/state.json` 状态机：done / skipped / pending / failed / blocked |

## 怎么跑

1. 从 [Releases · v1.1.0](https://github.com/Limitixy/thermal-cae-lab/releases/download/v1.1.0/AutoSim-1.1.0-portable.zip) 下载 `AutoSim-1.1.0-portable.zip`，解压到**不含中文和空格**的路径。
2. 双击 `AutoSim.exe`：GUI 可独立启动，看阶段、看状态、跑冒烟测试（不需要 nTop/Fluent）。
3. 要跑完整流水线，需要本机装有 **nTopology 6.1.2** 与 **Fluent 2025 R2**，并在 `configs/` 里把路径改成你的安装位置。
4. 校验包完整性：对照 `release/SHA256SUMS.txt` 与 Release 页 `sha256`。
5. 命令行：`AutoSim.exe --from fluent_mesh --case cases\demo.yaml`。

> 便携包里的 exe 未做代码签名，Windows 可能提示「未知发布者」；不放心就用源码跑（`python -m app.main`）。

## 源码结构

```
source/
├── app/          # GUI 入口、主窗口、事件循环
├── core/         # 九阶段实现、状态机、几何门、数值门
├── packaging/    # PyInstaller 规格、C# 引导器、版本信息
├── selftest/     # 冒烟测试与自检
├── templates/    # 工况模板
├── tools/        # 独立小工具
└── workflows/    # 任务编排脚本
```

## 踩过的坑

1. **先自动点按钮，后补状态机**：一开始每个脚本独立跑，失败就从头来，540 s 的重建浪费了十几次。
2. **几何门必须早于网格**：一个 0.18 mm 的缝宽错误，在 Fluent 里会表现为「网格质量差、发散」，排查两天；在几何门里是一行报错。
3. **人工卡点只能有一个**：`review_geom` 之后全自动；如果每步都要人看，自动化没有意义。
4. **打包不是最后一步**：把路径、日志、临时目录全部相对化，否则换台机器就跑不起来。

## 目录

```
03_simulation_autosim/
├── README.md
├── figures/01_pipeline.png
├── release/          # 构建产物不随仓库走，见 Releases
│   └── SHA256SUMS.txt
└── source/               # 58 文件，完整可读
```
