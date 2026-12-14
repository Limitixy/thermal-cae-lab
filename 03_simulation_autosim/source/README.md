# auto-sim — nTop 输入 → 参数注入出网格 → 人工审阅 → 按边界分组导出

这个包覆盖「完整半程 + Fluent 半程」：nTop 输入 → 参数注入出网格 → 人工审阅 →
按边界分组导出 `<输入名>-fluidmesh.msh` / `<输入名>-solidmesh.msh` → Fluent 合并（append）→ 四面体转多面体 →
自动建模（材料/边界/报告）→ 打开 Fluent GUI 并显示四条报告曲线 → 求解并保存 case/data。

- 几何不手搓：所有体、晶格、网格来自 notebook + 参数注入。
- 每次求值只跑一次：一次 ntopcl 求值会把挂进根组的所有 export 全部写出来。
- 人工闸门是阻塞的：窗口不点「确认继续」，流程不会往下走。
- 换案例只换 `cases/<版本>/` 里的 notebook 和两三个名字。
- `cases/` 现在是**空的**——等你放自己的 `.ntop`。

---

## 0. 第一次用：把你的 .ntop 放进来

一个案例 = `cases/` 下的一个文件夹，文件夹名就是版本号（`v1`、`v2`、`test-01`…）。
**包里现在没有任何案例**，`cases/` 是空的。

**方式 A（推荐，文件在哪都行，中文路径也行）**

```powershell
cd D:\auto-sim
python run.py --case v2 --new --notebook "D:\仿真自动化\模型案例2.ntop"
```

它会把 notebook 拷成 `cases\v2\input\geom.ntop`、写好 `cases\v2\case.yaml`，
并列出**这个 notebook 里可绑定的体名**（例如 `Cold-Plate`、`Flow-domain`）——
把这些名字填进 `case.yaml` 的 `export.bodies`（谁是固体、谁是流体）。

**方式 B（自己放）**

```
cases\v2\input\geom.ntop      ← 把你的 notebook 拷到这里（文件名必须是 geom.ntop）
python run.py --case v2       ← 第一次运行会自动生成 cases\v2\case.yaml 并打印体名清单
```

然后改 `cases\v2\case.yaml` 里的网格尺寸和 `export.bodies`，再跑：

```powershell
python run.py --case v2
```

## 1. 一条命令

```powershell
cd D:\auto-sim
python run.py --case v2
```

| 命令 | 作用 |
|---|---|
| `run.py` | 不带参数时打印"怎么加案例"说明 |
| `run.py --case v2` | 全流程（已有产物会自动跳过；`case.yaml` 不存在时按 `input/geom.ntop` 自动生成） |
| `run.py --case v2 --new --notebook "D:\x\y.ntop"` | 新建案例目录并把 notebook 拷成 `input/geom.ntop` |
| `run.py --case v2 --only intake,build` | 只重建 notebook（~2 s） |
| `run.py --case v2 --from review_geom` | 重开审阅闸门（不重算网格） |
| `run.py --case v2 --force` | 全部重跑 |
| `run.py --case selftest\smoke` | 6 秒级自检案例（粗网格，验证环境） |
| `run.py --case v2 --approve geom` | 无界面模式下写批准（console/CI 用） |
| `run.py --check-env` | 检查 nTopCL / nTop GUI / Fluent 是否都能找到（不需要 case） |

退出码：`0` 全部完成，`2` 有阶段失败或停在闸门（`04_review/request_geom.json` 在等你），
`3` 没给案例 / 案例目录里没有 `input\geom.ntop`（这时会打印"怎么放文件"的说明）。

环境要求：Python 3.10+（无第三方依赖）、nTop 6.1.2、ANSYS Fluent 2025 R2、Windows
（Tk 弹窗 + nTop GUI）。**不要求固定安装路径**：`ntopcl.exe` / `ntop.exe` / `fluent.exe`
会按下面顺序自动查找，找到哪个用哪个。

1. 参数表里的 `fluent.exe` 路径（存在时）；
2. 环境变量 `AUTOSIM_NTOPCL`、`AUTOSIM_NTOP_GUI`、`AUTOSIM_FLUENT`；
3. `%APPDATA%\AutoSim\paths.json` 的 `ntopcl` / `ntop` / `fluent`；
4. `PATH` 里的同名命令；
5. 常见安装目录（`Program Files\nTopology\*`、`*\ntop*\install`、`ANSYS Inc\v*\fluent\...`、`AWP_ROOT*`）。

检查当前机器是否都能找到：

```powershell
python run.py --check-env
```

缺工具时会打印搜索过的路径和三种配置方式，而不是在某个阶段深处抛 `FileNotFoundError`。

## 2. 目录结构

```
D:\auto-sim
├─ run.py                    入口（run / --approve / --new）
├─ new_case.py               新案例脚手架
├─ params.template.yaml      CLI 合并模板（nTop + Fluent，缺 case.yaml 时的兜底）
├─ params.ntop.template.yaml nTop 参数表模板（软件的第一个输入表）
├─ core\
│   ├─ engine.py             阶段引擎：目录布局、state.json、事件流、闸门异常
│   ├─ paths.py              外部工具路径解析（nTopCL / nTop GUI / Fluent）
│   ├─ stages.py             各阶段实现（nTop 半程 + review/export + Fluent 半程）
│   ├─ ntopio.py             .ntop 容器读写（变长头部、chunk、字面量表）
│   ├─ ntopsplice.py         「拼接器」：把模板案例的下游链拼进几何 notebook + 参数注入
│   ├─ review.py             nTop 启动、审阅请求/批准、Tk 弹窗
│   ├─ progress.py           progress.json 写入；tools\progress_win.py 是进度窗
│   ├─ plot.py               report 阶段的 SVG 图表（report.html）
│   └─ fluent.py             Fluent 半程（VKI→H5、建模、求解、残差/报告解析）
├─ app\                      桌面软件（窗口、并行运行、AI 助手、REST API）
├─ tools\progress_win.py     进度小窗（源码模式；打包版用 --progress 重入）
├─ workflows\ntop_review.yaml   intake→build→ntop_run→screen→review_geom→export_bv→Fluent
├─ templates\mesh_chain.ntop    下游链模板（原 模型案例.ntop，ASCII 名）
├─ packaging\                PyInstaller one-dir + 单文件安装器
├─ cases\                       你的案例（不随安装包分发；放 cases\<版本>\input\geom.ntop）
└─ selftest\smoke\              自检案例（粗参数，6 秒全链，验证环境用；不是你的数据）
```

单案例运行后（所有子目录名都是 ASCII）：

```
cases\v2\
├─ case.yaml                 参数（版本、输入、网格、导出、UI）
├─ input\geom.ntop           几何 notebook（你放进来的）
├─ 01_params\resolved.json   本次实际生效的全部参数（含默认值）
├─ 02_ntop\
│   ├─ <输入名>.ntop          拼接后的 notebook（几何 + 网格链，无边界块）
│   ├─ build.json            拼了什么/绑定了谁/注入了哪些字面量
│   ├─ <输入名>_out356.ntop   ntopcl -s 缓存过的版本（GUI 打开即见算好的网格）
│   ├─ ntop_356.log / ntop_356.stream.log
│   ├─ ntop_run.json         缓存笔记本 sha256、单元数、导出文件大小
│   └─ export_bv.json        分组结果（mode=manual|bare|boundaries）
├─ 03_mesh\
│   ├─ <输入名>-fluidmesh.msh 流体域（mm，VKI ASCII）
│   ├─ <输入名>-solidmesh.msh 固体域
│   └─ mesh_report.json      单元/面/点、zone 表、体量告警
├─ 04_review\
│   ├─ request_geom.json     待审清单（每个产物的 sha256 + 大小 + 完整路径）
│   └─ approval_geom.json    批准记录（绑定 sha256，上游一变即失效）
├─ 05_fluent\                （下一步）
└─ 06_result\state.json + events.jsonl
```

## 3. 阶段

| 阶段 | 做什么 | 关键产物 |
|---|---|---|
| `intake` | 校验参数、记录模板 sha256 | `01_params/resolved.json` |
| `build` | 把下游链拼进 bodies-only notebook，写入网格/导出参数（晶胞在 notebook 内，不覆盖），`ntopcl -t` 自检可加载 | `02_ntop/<输入名>.ntop`、`build.json` |
| `ntop_run` | 一次求值导出两个 .msh（带 `-s` 缓存），进度窗跟随 ntopcl 日志并显示案例名 | `03_mesh/*.msh`、`<输入名>_out356.ntop`、`ntop_run.json` |
| `screen` | 从 .msh 头/尾部读单元数与 zone 表 | `03_mesh/mesh_report.json` |
| `review_geom` | 打开 nTop + 弹窗（统计、zone 列表、**导出出口地址**、文件完整路径），阻塞等确认；点「确认继续」时先校验 `.msh` 的 zone 表 | `04_review/request_geom.json`、`approval_geom.json` |
| `export_bv` | **默认手动导出**（`export.manual_export: true`）：只读 `03_mesh/*.msh` 的 zone 表、刷新报告并记录 `mode=manual`，**不调用 nTop，因此不会重算网格链**；仅当设为 false 时才按 FE Mesh 归属自动重新导出（会重算网格链约 8 min） | `02_ntop/export_bv.json` |
| `fluent_mesh` | 两个 `.msh` 转 Fluent 原生 HDF5 并 append 成 `combined.msh.h5`（不改网格） | `05_fluent/fluent_mesh.json` |
| `fluent_setup` | mm→m、四面体转多面体、材料/能量/层流/边界/交界面/报告定义 → `case.cas.h5` | `05_fluent/case.cas.h5` |
| `fluent_run` | 以 GUI 模式打开 Fluent，显示三条报告曲线 + 残差曲线，迭代并保存 case/data | `05_fluent/case_solved.*`、`06_result/solve.json` |

`build` 的拼接逻辑：从模板案例里沿 `export_cfd_mesh` 回溯出
`implicit_to_mesh → remesh → volume mesh → fe_volume_mesh → export` 这条链
（不含原文的边界/选择盒分支），导入后把起点改绑到当前 notebook 的隐式体，
再把毫米参数写进对应字面量。导出列表默认清空——边界由人在 nTop 里画。

## 4. 参数（`case.yaml`）

输入 notebook 一律为 bodies-only：几何由 notebook 自身定义；`build` 只负责把
`templates/mesh_chain.ntop` 的网格/导出链拼进去，所以参数表里没有 `geometry` 段。
晶胞（lattice / cell）同样在 notebook 里定义：参数表没有 `cell` 段，
build 不会改写 notebook 的晶胞尺寸（旧表的 `cell:` 会被忽略并在校验警告里提示）。

```yaml
case_id: v2
input:
  template: input/geom.ntop                 # 相对本案例目录；也可写绝对路径
  chain_template: ../../templates/mesh_chain.ntop
mesh:
  tolerance_mm: 0.05       # Mesh from Implicit Body 的 tolerance（体素=一半）
  min_mm: 0.01             # 最小特征尺寸
  min_edge_mm: 0.01        # Remesh 的最小边长
  size_mm: 0.05            # 面网格 edge length（旧整本模式用）
  growth: 1.5
  remesh_edge_mm: 0.2      # Remesh Surface
  remesh_growth: 1.2
  volume_edge_mm: 0.2      # Volume Mesh
  volume_growth: 1.2
export:
  dir: auto                # auto → 本案例 03_mesh；也可写绝对路径
  output_node: 356
  output_nodes: [356, 397] # 一次求值即可覆盖，第二个只在缺文件时兜底
  bodies: {fluid: Flow-domain, solid: Cold-Plate}   # 按名字绑定隐式体
  inject_boundaries: false # false（默认）= 审阅时在 nTop 里手画边界；true = build 自动注入模板边界盒（仅 9×9×1 模板几何）
  manual_export: true      # true（默认）= 边界和导出都在 nTop 里手动完成，export_bv 只读 .msh、不调 nTop；false = 审阅后自动重新导出（会重算网格链约 8 min）
ui:
  dir_labels: en           # en | zh（子目录命名）
  mode: dialog             # dialog | console | auto
  progress_window: true    # nTop 运行时弹进度窗
  open_ntop: true          # 闸门自动打开 nTop
run:
  timeout_s: 14400
```

`mesh.fluid` / `mesh.solid` 可以各写一个子表覆盖全局值（分体参数）。

## 5. 人工闸门怎么用（边界 + 导出都由你手动完成）

1. `ntop_run` 完成后 `review_geom` 暂停，自动打开 nTop（`<输入名>_out356.ntop`，**已带计算结果缓存**）并弹出审阅窗：
   上方是 fluid/solid 的单元/面/点、cell zone 与 boundary zone 列表；中间「导出出口」列出
   `03_mesh` 下两个 `.msh` 的完整地址（这些地址在 build 时已写进导出块，**不需要另选路径**）；
   下面是每个产物的完整路径。可一键复制路径 / 打开导出目录。
   进度窗标题显示案例名，**关掉进度窗不会影响计算**；在软件“并行运行”列表里双击该行、
   点“进度”列的“打开”或右键，都能重新打开。
2. 默认 `export.inject_boundaries: false`：**边界条件不自动生成**。给每个 FE Mesh 新建
   CFD Boundary 块（块名可自由命名，不必叫 inlet/outlet，也不用改 Fluent 参数表的
   zones——程序按类型识别：入口=velocity-inlet、出口=pressure-outlet、加热面=名字含
   heat/hot/加热 的 wall 或参数表 `heat_face.zone`），接到对应 `export_cfd_mesh` 块的
   boundary 列表。入口/出口个数不限，几何变了不用改参数表。
   （若参数表写 true，`build` 时已用模板的边界盒自动注入，仅适合 9×9×1 模板几何。）
3. **直接在 nTop 里计算这两个导出节点**（流体 356 / 固体 397）。`.msh` 会就地刷新并带上
   命名边界；**不要按 Ctrl+S**——保存会让 nTop 丢掉已算好的网格缓存，下次导出又会重算整条链。
4. 回审阅窗点「确认继续」：程序读 `.msh` 尾部 zone 表按角色校验——缺入口/出口会红字
   拒绝（必须回 nTop 补块）；只缺加热面则只提醒（确认后仍可继续，Fluent 跳过加热面
   热流设置）。`export_bv` 同样校验，缺入口/出口会立即拒绝，不会进入 Fluent。
   检查通过后写批准记录。
5. `export_bv`（手动模式）只读 `.msh` 校验 zone 表并记录 `mode=manual`，不调用 nTop；
   随后自动进入 Fluent 半程（`fluent_mesh → fluent_setup → fluent_run`）。

若没算导出节点就点确认，校验会失败；强行继续也会在 `export_bv` 立刻被拦下并提示重新计算导出
节点，不会进 Fluent，也不会重划网格。把 `export.manual_export` 设为 false 可回到旧行为：
确认后由程序自动重新导出（会重算网格链，8 线程约 8 分钟）。

无界面模式：`run.py --case v2 --approve geom` 写批准，再 `--from review_geom`。

## 6. 换案例 / 换隐式体

```powershell
python run.py --case v3 --new --notebook "D:\仿真自动化\模型案例2.ntop"
python run.py --case v4 --new --template-case v2     # 同参数，只有几何不同
```

- 每次 `--new`（或第一次跑某个只有 `input\geom.ntop` 的目录）都会打印该 notebook 里
  **可绑定的体名**（`core.var<implicit>` 那类，例如 `Cold-Plate` / `Flow-domain`），
  照抄进 `export.bodies` 的 `fluid` / `solid` 即可。
- 笔误时 `splice` 会报 `needs body ... available bodies: [...]`，同样把可用体名列给你。
- 目标 notebook 结构不同（体名、导出节点 id 不同）时，只需改
  `export.bodies` / `export.output_node(s)`；链本身来自 `templates/mesh_chain.ntop`。
- 全流程不依赖中文路径：`cases\` 下只有 `input\geom.ntop` 这类 ASCII 名，源文件可以从
  任意中文目录拷进来（`--new --notebook` 会做这件事）。

## 7. 已验证的规模与耗时（参考案例：tolerance 0.05 / edge 0.2 / 晶胞 1.2³）

| 阶段 | 耗时 | 结果 |
|---|---|---|
| build | ~2 s | 136 节点 notebook（几何 86 + 链 50） |
| ntop_run | **540 s**（9 min） | fluid 225 MB / 2,912,486 单元；solid 219 MB / 2,832,003 单元 |
| screen | <1 s | 1 cell zone + 1 boundary zone（无边界时仅 `default_exterior`） |
| review_geom | 等人 | — |
| export_bv | 手动 0 s | manual 模式只读 .msh 校验并记录；设 false 时自动导出 0–600 s |

粗参数自检（`selftest\smoke`：tolerance 2.0 / edge 2.0）：全链 6 s 到闸门。

## 8. 排障速查

| 现象 | 原因/处理 |
|---|---|
| `notebook failed to load` | 容器改写坏了：用 `python tools/check_ntopio.py` 回环校验 |
| nTop 里等很久没动静 | notebook 结构被改过 → nTop 丢缓存整链重算（0.05/0.2 参数约 9 min），属正常 |
| `no CFD Boundary ...` 报错 | 只画在了一个域上，或块类型不对：两个 FE Mesh 都要建块并接到导出块 boundary 列表（入口块=velocity-inlet、出口块=pressure-outlet）；确实没有边界时把 `export.manual_export` 设为 false 走自动裸导出 |
| `.msh` 里没有命名 zone | 没在 nTop 里计算导出节点、没给 FE Mesh 建 CFD Boundary 块，或块没接到 `export_cfd_mesh` 的 boundary 列表（导出后仍只有 `default_exterior`）；`inject_boundaries: false` 时不会自动生成 |
| 审阅窗提示“没有检测到加热面” | 只是提醒：入口/出口不受影响，确认后 Fluent 会跳过加热面热流。若确实有加热面，把块名改成含 heat/hot/加热，或把 `heat_face.zone` 改成实际 zone 名，再重算导出节点 |
| 界面像卡住、按钮点不动 | 先在运行日志里看最后一行；旧进程里改的代码不会热更新，关掉 AutoSim 重开。界面内部异常会写入 `%LOCALAPPDATA%\AutoSim\gui_errors.log`，把它发出来即可定位 |
| 点“浏览…”后没反应 | 文件选择框可能开在其它显示器/窗口后面；日志里会有 `[浏览] 打开` 与 `[浏览] … 已返回` 两行，可判断卡在对话框还是后续处理 |
| `Invalid path` | `export.dir` 目录必须存在且为绝对路径（`auto` 已处理） |
| 弹窗关了任务停在 `pending` | 正常：`run.py --case v2 --from review_geom` 重开，不重算 |

## 9. Fluent 半程（append → 多面体 → 报告曲线 → GUI 求解）

参数模板是 `params.fluent.template.yaml`（英文注释）；`case.yaml` 里的 `fluent:`
块是它的精简副本。一条命令跑完整条链：

```
python run.py --case v1 --only fluent_mesh,fluent_setup,fluent_run
```

| 键 | 含义 |
|---|---|
| `threads` | Fluent 并行核数；`fluent_mesh` / `fluent_setup` / `fluent_run` 都读取此值（workflow 不再写 `with.threads`，避免覆盖参数表）。命令行固定为 `-tN`，0/负数回退 8；实际能开多少还受 license 与内存限制 |
| `materials.fluid` | pg25：密度 1024、比热 3960、导热 0.478、粘度 2.75e-3 |
| `materials.solid` | `copper`（Fluent 数据库默认铜，从 material database copy） |
| `boundaries.inlet` | `flow_l_min: 2.5`、`t_in_c: 40`；入口面积由 VKI `.msh` 反算（v1 为 17.6 mm² → 速度 ≈ 2.37 m/s） |
| `boundaries.outlets` | 四个 `outlet*`：表压 0、`prevent_reverse_flow: true`、回流总温 40 °C |
| `boundaries.heat_face` | 加热面热流 2 000 000 W/m²（可选；识别不到加热面时跳过，并在日志/`export_bv.json` 的 `reminders` 里提示） |
| `interface.auto_create` | 一次性配对 `solid-wall ↔ fluid-wall`；Fluent 自动 "slitting … coupled wall with shadow"，即 CHT 耦合壁 |
| `solver` | coupled、迭代上限、残差 1e-6、hybrid 初始化 |
| `reports` | `inlet_pressure`、`outlet_velocity`、`heat_face_temperature` 三条表面报告 + 残差图；zones 按角色自动映射到实际 zone 名，无加热面时该条自动省略；`show_in_gui: true` |

阶段行为：

- `fluent_mesh`：`/file/read-mesh` + `/file/write-mesh` 把 nTop 的 VKI `.msh` 转成
  Fluent 原生 `.h5`，再 `/file/append-mesh` 合并；这一步只合网格，不动单元。
- `fluent_setup`：读合并网格 → `/mesh/scale 0.001`（nTop 单位是 mm）→
  `/mesh/polyhedra/convert-domain`（四面体→多面体）→ 材料/能量/层流/边界/交界面/
  报告定义与报告文件 → `/file/write-case` 保存 `case.cas.h5`。
- `fluent_run`：GUI 模式（不传 `-g`）读 `case.cas.h5`；先 hybrid 初始化并做 1 步预热
  （Fluent 在没有任何 monitor 数据前会报 “There is no data available for …”，
  预热后 `/solve/report-plots/plot` 才能显示三条报告曲线、
  `/solve/monitors/residual/plot` 显示残差曲线；窗口随后随迭代实时刷新），再迭代到上限，
  最后 `/file/write-case-data` 保存；解析 `.trn` 写 `06_result/solve.json`。

注意：

- 并行参数必须连写：`-t8`/`-t32` 才起 8/32 个 MPI 节点，`-t 8` 只起 1 个。
- 多个 Fluent 可以**并行**：每个案例在自己的 `05_fluent` 目录里起独立会话，互不共享文件；
  本机实测两个 `-t8` 实例可同时运行。限制是 license 座位（`1055@localhost`）与 CPU/内存：
  每个 `-tN` 实例占 N 个 MPI 进程，并行时建议把每案例 `threads` 调小（如 8），总和不超过物理核数。
- 异常后先清理残留的 `fl_mpi2520`/`fl2520`/`mpiexec` 再重试（软件“停止”会按案例目录自动清理）。
- “thermal via systerm”按 coupled（CHT）处理——界面自动生成 shadow 耦合壁；若确实要走
  System Coupling，把 `interface.coupled` 改为 false 并另配。
- 四条曲线 = 三条报告曲线（入口压力/出口流速/加热面温度；没有加热面时是两条）+ 残差曲线。

更细的技术内幕（容器格式、ntopcl 参数、缓存语义、zone 表、拼接器实现）见 [NOTES.md](NOTES.md)。

## 10. 桌面软件（AutoSim.pyw）与 AI 助手

`AutoSim.pyw` 是把上面那条链路包装成的窗口：选一个 nTop 文件 + 两份参数表，点“开始运行”，
软件会现场生成 `cases/<案例编号>/`（`case.yaml` + `input/`），再调用 `run.py --case <编号>`。
窗口启动时会在运行日志里打印三行“环境：nTopCL / nTop GUI / Fluent = ...”；某个工具找不到时
会显示“环境警告”，按提示配置路径即可，不必改源码。

**启动**（任选其一）：

```
双击 AutoSim.vbs                 # 推荐：pythonw 启动，全程无黑窗
双击 AutoSim.bat                 # 兜底：会有一瞬间黑窗（Windows 对 .bat 的限制）
python  AutoSim.pyw              # 控制台启动（需带 Tk 的 Python 3）
```

`AutoSim.vbs` 优先用内置 Python 运行时的 `pythonw.exe`，找不到再退回 PATH 里的 `pythonw`。

**输入窗口**

| 控件 | 说明 |
|---|---|
| nTop 文件 | 任意文件名（不要求 `geom.ntop`）。软件会把它复制成 `input/<文件名>`，并把 `input.template` 改成这个相对路径 |
| nTop 参数表 | 默认 `params.ntop.template.yaml`（网格/导出/审阅/运行；晶胞在 notebook 里，本表没有 cell 段） |
| Fluent 参数表 | 默认 `params.fluent.template.yaml`（Fluent 半程全部参数，含运行步数） |
| 案例编号 | 留空 = 用 nTop 文件名；只允许 ASCII |
| 输出目录 | 所有案例都放在这里（默认 `cases\`）；输入与生成物分目录归档，见下 |

生成规则：nTop 参数表提供除 `fluent:` 以外的所有段；Fluent 参数表提供顶层 `fluent:` 段（从
`fluent:` 行到文件末尾）。合并后用 `core.cfg` 解析并校验，有错直接弹窗指出。
案例目录已存在时会问“清空重来 / 沿用已有”。

每个案例一个目录（`<输出目录>\<案例编号>\`），输入与生成物分开：

```
<输出目录>\<案例编号>\
├ case.yaml              合并后的参数
├ input\<文件名>.ntop    你选择的 nTop 文件（保留原文件名，仅做 ASCII 化）
├ 01_params\ 02_ntop\ 03_mesh\ 04_review\ 05_fluent\ 06_result\
```

注意：输入 notebook 一律是 **bodies-only**（几何在 notebook 里，参数表没有 `geometry:` 段）；
`build` 只负责把 `templates/mesh_chain.ntop` 的网格/导出链拼进去。软件会把 `mesh_chain.ntop`
复制到案例目录并把 `chain_template` 指向它，所以案例目录可以整体移动。

**衔接**：`fluent_mesh` 阶段依赖 `export_bv`（见 `workflows/ntop_review.yaml`）——在 nTop 里手动
计算两个导出节点、回审阅窗点“确认继续”并通过 `.msh` zone 表校验后，Fluent 半程会自动开始，
不需要再跑第二条命令。

**温度单位**：`fluent.temperature_units: C` 会让 setup journal 先执行
`/define/units/temperature c`，之后 Fluent 的对话框、报告文件（`inlet_pressure.out` /
`outlet_velocity.out` / `heat_face_temperature.out`）、报告曲线与 `solve.json` 里的温度
全部是摄氏度；填入的 40 °C 也按摄氏度送进边界对话框。

**运行步数**：`fluent.solver.iterations`（默认 150，模板同值）即“运行步数”，
`limits.max_iterations: 2000` 只是安全上限。

**多方案并行（本版新增）**

同一个窗口可以同时跑多个方案：每点一次“开始运行”就启动一个独立进程（同一案例不会重复启动），
“并行运行”列表一行一个方案，显示 案例 / 阶段 / 状态 / 已运行 / 进度；选中哪一行，日志区就显示
哪个方案的日志。

- 重新打开 nTop 进度窗：双击该行、点“进度”列的“打开”，或右键菜单“打开进度窗口”；进度文件取
  该案例最新的 `progress.json`（`10_ntop/` 下按 mtime 倒序）。源码版和打包版都可用，关掉进度
  小窗不影响计算。
- 暂停 / 继续 / 停止都只作用于**选中的那一行**：暂停会挂起该方案的全部进程（nTop、Fluent 一起停），
  继续后从原处接着跑。停止会直接终止该方案的整个进程树（**暂停中的方案也能直接停**，不需要先继续），
  并清理它遗留的后台窗口（nTop 审阅窗、Fluent GUI、进度小窗、残留的 ntopcl）；即使这一行已经跑完，
  点“停止”也会把该案例仍在后台的窗口清掉。“停止全部”一次处理所有方案（会二次确认）。
- 内存不足自动保护：软件每 2 秒检查可用内存，低于阈值（默认 1024 MB，可在“API 设置 →
  参数配置表”里改 `mem_min_free_mb`，`pause_on_low_mem` 可关闭）且至少两个方案在跑时，会
  自动暂停**最后启动**的那个方案并弹窗提示，其他方案继续；在列表里选中它点“继续选中”即可恢复。
- 并发建议 2~3 个：多方案会争抢 CPU 与磁盘，Fluent 求解尤其吃内存；暂停不占 CPU，但仍占磁盘与
  进程句柄。
- 命令行/API 也支持多方案：`GET /runs`、`POST /pause?run=<id>`、`/resume?run=<id>`、
  `/stop?run=<id>`（不带 run 即停止全部）。

**AI 助手（多家服务商 + 思考强度）**

- 点“API 设置”选服务商（DeepSeek / OpenAI / Claude(Anthropic) / Kimi / 通义千问 / 智谱 GLM /
  自定义 OpenAI 兼容），预置会自动带出 base URL 与 model；填 key 后保存到
  `app/agent_config.json`（不入库），也可用环境变量（`DEEPSEEK_API_KEY`、`OPENAI_API_KEY`、
  `ANTHROPIC_API_KEY` 等，见 `app/agent.py` 的 `PROVIDERS`）。
- “参数配置表…”可编辑 `agent_config.json` 的全部键（provider、api_key、base_url、model、
  temperature、timeout_s、max_tokens、reasoning_effort、api_port、api_token），带数值校验，
  也可直接“打开 JSON 文件”；“测试连接”会真的发一条最小请求验证 key。
- 对话窗口上方“思考强度”滑条：关 / 低 / 中 / 高。OpenAI 系走 `reasoning_effort`，Anthropic 系
  走 `thinking.budget_tokens`；不支持该参数的服务商只保存设置、不影响请求。
- 运行以非 0 退出时自动唤醒助手（阶段 + 日志末尾），给出“阻塞在哪一层 + 2~4 条修复动作”，可继续
  对话协商；“诊断当前状态”可随时主动拉起；“清空对话”重置上下文；助手只建议，不自行执行。

**对外接口（给其他 AI / 脚本调用）**

“对外接口”按钮启动一个只监听 `127.0.0.1` 的 REST API（默认 8765，可设令牌），其他软件/Agent
可以直接驱动 AutoSim，不必点界面：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 存活 + 版本 |
| GET | `/status` | 汇总：`running / paused / runs[] / free_mb`；`?run=<id>` 查看单个方案 |
| GET | `/runs` | 运行列表（key / 案例 / 状态 / 阶段 / 已运行 / pid） |
| GET | `/log?run=<id>&tail=200` | 某个方案的日志尾（不带 run 取第一个运行中的方案） |
| POST | `/run` | JSON：`ntop`（必填）、`ntop_params`、`fluent_params`、`out_dir`、`case_id`、`reuse` |
| POST | `/pause?run=<id>` | 暂停某个方案 |
| POST | `/resume?run=<id>` | 继续某个方案 |
| POST | `/stop?run=<id>` | 停止某个方案；不带 run 停止全部 |
| POST | `/chat` | JSON：`message`（或 `messages` 数组），返回 AI 回复 |

鉴权：`X-AutoSim-Token: <令牌>` 头或 `?token=<令牌>`；不设令牌则只接受本机匿名调用。示例：

```
curl -X POST http://127.0.0.1:8765/run -H "Content-Type: application/json" ^
     -d "{\"ntop\":\"D:/work/my-part.ntop\",\"out_dir\":\"D:/work/autosim\"}"
curl http://127.0.0.1:8765/status
```

也可以不开窗口、直接起接口：`python -m app.api --port 8765 --token secret`。

文件：`app/params.py`（参数表合并/校验）、`app/agent.py`（多家 AI 客户端）、`app/api.py`
（本地 REST API）、`app/runs.py`（多方案运行管理：启停/暂停/继续/内存监控）、`app/gui.py`（窗口）、
`AutoSim.pyw`（入口）、`AutoSim.vbs`（无黑窗启动）、`AutoSim.bat`（兜底）。

**接下来可按收益加的东西**：任务队列与断点续跑（当前已支持并行，可再加排队与并发上限）；把审阅窗口
内嵌进软件（现在仍是独立 Tk 窗口）；参数表版本化与对比；结果一页纸摘要（KPI + 曲线，自动生成）；
批量提交多个 nTop 文件；把 REST API 包成 MCP 工具供 AI Agent 直接编排；失败自动重试/回滚；
GPU 或多机求解。


## 11. 打包成安装包

仓库带完整的打包脚手架 `packaging/`：

| 文件 | 用途 |
|---|---|
| `packaging/AutoSim.spec` | PyInstaller one-dir 配置（窗口化、无控制台） |
| `packaging/build_exe.ps1` | 构建 `dist/AutoSim/AutoSim.exe`（缺 PyInstaller 时自动安装） |
| `packaging/build_installer.ps1` | 生成 `dist/AutoSim-Setup-<版本>.exe` 和便携 zip |
| `packaging/installer/` | boot.cs 引导安装器、asInvoker 清单、安装/卸载脚本 |

构建（Windows + Python 3.10+；安装包用系统自带的 .NET Framework 4.x `csc.exe` 编译）：

```powershell
powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1
powershell -ExecutionPolicy Bypass -File packaging\build_installer.ps1 -Version 1.0.0
```

产物：

- `dist/AutoSim/AutoSim.exe`：one-dir 绿色版，双击即用；
- `dist/AutoSim-Setup-1.0.0.exe`：单文件安装包（C# 引导程序，无需 7-Zip/Inno Setup，不弹 UAC）；
- `dist/AutoSim-1.0.0-portable.zip`：绿色版压缩包。

安装包行为：双击后显示进度窗并直接安装 → 装到 `%LOCALAPPDATA%\Programs\AutoSim`（当前用户，无需管理员）→
创建开始菜单/桌面快捷方式 → 在“设置 → 应用”注册卸载项 → 启动 AutoSim。卸载用
“设置 → 应用”或安装目录下的 `uninstall.cmd`；升级保留 `%APPDATA%\AutoSim` 的 AI/API 配置。

打包内容：`app/`、`core/`、`workflows/`、`templates/`、三份参数模板、`selftest/smoke`
（仅 `case.yaml` + `input/geom.ntop`）、README/NOTES、AI 配置示例。**不包含** `cases/`
（用户数据，可能数 GB）、本地 `app/agent_config.json`（含 key）、`dist/`、`build/`。

打包后的差异：

- `ROOT` 在冻结模式下解析为 EXE 所在目录（源模式是仓库目录）；
- AI 配置改存 `%APPDATA%\AutoSim\agent_config.json`（安装目录通常无写权限），打包里没有 key；
- 进度小窗在打包版同样可用：主进程用 `AutoSim.exe --progress <progress.json> --case <案例> --stage <阶段> --keep`
  重新进入自身来开窗（`--keep` 让窗口在 nTop 完成后保留，方便回看失败前进度）；双击运行列表也能重开；
- `AutoSim.exe --api` 可在不打开窗口的情况下启动本地 REST 接口（见 §10）。

发布前检查：`python run.py --case selftest\smoke --force` 通过；`dist\AutoSim\AutoSim.exe --api`
的 `GET /health` 正常；安装包能正常安装、创建快捷方式并卸载。
