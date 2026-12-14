# NOTES — 实测得来的技术内幕（改代码前必读）

本文件记录的是**跑出来的事实**，不是文档抄来的。日期：2026-11-26。

## 1. nTop 6.1.2 / ntopcl

- `ntopcl` 在 `D:\ntop6.1.2\install\ntopcl.exe`（当前在 PATH 里）。2026-12-01 起不再
  依赖固定路径：`core/paths.py` 按「参数表 exe → 环境变量 → paths.json → PATH →
  常见安装目录」解析；用 `run.py --check-env` 可打印实际使用的三个可执行文件。
- CLI：`-t/--template`（生成输入输出模板，可当"能否加载"自检）、`-i/--input`、
  `-j/--json`、`-o/--output`、`-s/--save`、`-v/--verbose 0-2`、`-m/--maxthreads`、
  `--logfile`、`--trustnotebook`。
- **`--logfile` 必须用 `=` 形式**（`--logfile=path`）；两 token 写法只会打 usage。
- 自检 `ntopcl <输入名>.ntop -t` 的退出码是 1，成功标志是 stdout 里出现
  `[E]: Error generating output template : Output of function not set`
  （`stages.LOAD_OK_MARK`）——不要用退出码判断。
- **进度只能数 `complete` 行**：日志里每个块一行 `<name> complete <ms>`，全文只有
  一条 `start`（`Notebook started`）。
- **stdout 是块缓冲**（管道时能停十分钟不动），所以进度窗必须 tail `--logfile` 文件
  （它是逐行 flush 的）。`--logfile=...` 与 stdout 都会在结束时给出
  `[I]: nTop successfully built.` / `[I]: Logout successful`。
- `-s/--save` 把结果缓存进 notebook：粗网格 92 KB → 12.4 MB；0.05/0.2 参数 92 KB → **815 MB**。
  缓存版的 GUI 打开即见网格，操作时要改边界只算边界块。
- **改了 notebook 结构 = 缓存全废**（实测：把旧 cache chunk 塞进结构不同的 notebook，
  `Mesh_0/Mesh_1` 仍各重算 33 s）。增删块、改块图、改块输入都会触发整链重算；
  只改**字面量值**（尺寸/增长率）也会重算对应下游。
- 改 `fn['output']` 不影响求值范围：root group 里的导出块都会被算（一次运行出两个 msh）。

## 2. .ntop 容器（`core/ntopio.py`）

```
header = magic(8) + u64 目录条数 N + N × [name(16) + u64 累计结束偏移] + 80 字节 0
chunk   = magic(8) + name(16) + name2(16) + u64 payload_len + 80 字节 0 + payload
```

- GUI 存的文件 N=10、header 344 B（第 8 字节的 u64 是 0，按 10 条读）；
  `ntopcl -s` 存的文件 N=7、header 272 B（u64=7）。**必须按 N 变长解析**，写死 344
  会错位 72 B 并报 `KeyError: unknown chunk 'turhe'`。
- 目录里的 u64 是**累计结束偏移**（相对 header 末尾），写完按 chunk 顺序重算即可。
- `json/fn`、`json/index` 不是顶层 chunk：它们在 `ntopfn/main` 的 payload 里
  （main 也是一个容器，无目录头）。`obj_container/leaves` 的 payload 是
  `8 字节 prolog + 容器[json/index]`；**第一个** `json/index` 才是字面量表
  （`[{"id":"255","type":"real","value":{"value":5e-05}}]`），第二个是 mass-props 缓存。
- 单位：几何字面量存**毫米**（9.0），网格标量字面量存**米**（5e-05 = 0.05 mm），
  vector 字面量（晶胞尺寸 981）是米制 `{value:[{isFinite,val}]}`。
- 回环校验：`python tools/check_ntopio.py` 对四个文件读写后逐字节相同。

## 3. 拼接器（`core/ntopsplice.py`）

- `splice(target, donor, out, mesh, export_dir, export_nodes, cell_size_mm, fluid_body, solid_body)`
  1. 从 donor 的 `export_cfd_mesh` 节点出发，沿 inputs 回溯出闭包（默认跳过边界列表的子树），
     保留 50 个节点（implicit_to_mesh×2 / remesh×2 / volume×2 / fe×2 / export×2 及字面量）。
  2. 把两条链的起点改绑到 target notebook 里的隐式体：按 `export.bodies` 名字找，
     找不到时报 `available bodies`。
  3. 按链成员分别写 mesh 参数（tolerance/min/remesh edge/growth/volume edge/growth），
     全部毫米→米；`cell_size_mm` 写 981 这类 vector。
  4. 清空导出列表（`imports[3]` 的 list 节点）——边界由人在 nTop 里画。
- 命名冲突加 `_chain` 后缀；导入节点按 donor root 顺序追加进 target root。
- `eval_node_count()` = root children 闭包里 func 非空的块数，用作进度条分母
  （几何 notebook 拼接后 = 66；加边界块后 = 98）。

## 4. .msh（VKI ASCII）

```
(0 "VKI ...")
(12 (0 1 <hex cells> 0))     # cell 总数
(13 (0 1 <hex faces> 0))
(10 (0 1 <hex nodes> 0 3))
...
(12 (1 1 <hex> 11 2))        # zone 1：ztype 11 / elemtype 2(tet)
(13 (2 1 <hex> 2 3))         # zone 2：ztype 2(interior) / 3(tri)
文件尾： (0 "Zones:")  (45 (id type name)())  (45 (3 wall fluid-wall)()) ...
```

- 只有**文件尾的 zone 表**可靠（数据块里是 zone id，不是名字）。
- nTop 按边界块的枚举写 Fluent 类型：`velocity-inlet` / `pressure-outlet` / `wall`。
- **cell zone 名是 FE 网格对象名**（`solid-7`、`solid-3`），和流体/固体无关；
  别拿它判断域。
- 无边界时只有一个 `default_exterior`（wall 类型）zone。
- 单位：坐标是 mm（包围盒 13.02 × 13.02 × 4.71 mm 对应 9 mm 板 + 2 mm margin）。

## 5. Fluent（下一步要用到的既有结论）

- `fluent.exe` 在 `d:\Program Files\ANSYS Inc\v252\fluent\ntbin\win64\`，真求解器 `fl2520.exe`。
- 中文路径会乱码；GUI 模式需要 journal 文件；菜单 y/n 必须显式回答。
- 旧流程踩过：`merge_fe_meshes` 块本机不存在；`implicit_to_mesh` 吃 list 会产出 Mesh List；
  Fluent `/file/import` 没有合并。所以固液合并只能靠"两个导出块各自带自己的边界"
  （也就是本包 `export_bv` 的做法）。

## 6. 已知的坑（都是血）

- **改结构就重算**：为了让人工审阅只算边界，`build` 阶段直接把 notebook 定稿（不注入边界），
  审阅窗打开的是已经 `-s` 缓存过的 `<输入名>_out356.ntop`。注意：在 nTop GUI 里改过并保存后，
  这个缓存会失效，`export_bv` 导出带边界分组的 .msh 时会重算一次网格链（约 8 min，8 线程）；
  这是导出阶段的重新求值，不是从 intake 重跑。未修改的缓存 notebook 用 ntopcl 复跑是可复用的
  （实测 5.7M 网格的 smoke：全步骤 ms 级，总 2.9 s）。
- **0.12 mm 晶胞 z 间距 + 0.5 mm 边长 网格不出来**：solid 的 TIM 只有 0.1 mm，
  粗边会自交（`Number of intersecting triangle pairs: 6`）；1.2³ 晶胞配 0.5 mm 边可以（8.3 min）。
- **体积网格被 surface 分辨率主导**：tolerance 0.05（体素 0.025）时，edge 0.2 与 0.5 的单元数
  几乎一样（2.91M vs 2.90M）。
- **0.05 mm 全参 + 0.05 面网格**：fluid 28.0M / solid 17.8M 单元、62 min（旧案例作参考）。
- 导出目录必须**先存在且绝对路径**，否则 `FE Mesh File Data_15: Invalid path` →
  `Output block is unbuilt`。
- 审阅批准绑定 sha256：任何产物变了旧批准立即失效（`approval is stale`）。
- PowerShell 5.1 用 `Set-Content` 写 UTF-8 会写坏中文；脚本里硬写中文路径会让 GDI+ 截图失败。
- 用 `python -c @'...'@` 传内嵌引号会被吃掉：一律落盘 .py 再跑。

## Fluent 半程（2025 R2 / v252）

- `fluent.exe`：`d:/Program Files/ANSYS Inc/v252/fluent/ntbin/win64/`；license 1055@localhost。
  启动横幅会写 “license enables 4-way parallel execution”，但实测连写 `-t8` 可起 8 个
  MPI 节点（n0..n7），旧案例也一直用 8 进程；**并行参数必须连写**：`-t8` 起 8 个节点，
  `-t 8` 只起 1 个（单核，慢十几倍，看似“卡住”）。
- 多个 Fluent 会话**可以并行**（各案例独立 `05_fluent` 工作目录，互不共享文件；实测两个
  `-t8` 实例同时跑）。限制是 license 座位、核数与内存：并行时把每案例 `threads` 调小，
  各实例 MPI 进程数总和不要超过物理核数。异常退出后仍先清 `fl_mpi2520/fl2520/cx2520/mpiexec`
  再重试，否则下一个会话会在 “distributing mesh” 卡住（节点空转、CPU 极低）；
  软件“停止”/关软件会按案例目录清理这些残留（2026-11-27 起）。
- nTop 的 VKI `.msh` **不能**直接给 `tmerge`：节点 zone 头会被按单元数写坏，
  solver 报 `Node ID … out of declared range`。正确路径：meshing 模式
  `/file/read-mesh` + `/file/write-mesh` 转成 Fluent 原生 `.h5`，再
  `/file/read-mesh fluid.h5` + `/file/append-mesh solid.h5`（append 的文件名列表
  用空行结束；否则下一条命令会被当作文件名）。
- 单位：nTop 网格是 mm；solver 里 `/mesh/scale 0.001 0.001 0.001` 后
  `/mesh/polyhedra/convert-domain`（5.7M 四面体→多面体，8 节点约 3 min），
  `/mesh/check`，再 write-case。
- 交界面：`/define/mesh-interfaces/create` 输入名字 + 空行（自动配对）即可配对
  `solid-wall ↔ fluid-wall`；Fluent 会 “slitting … coupled wall with shadow”，
  即 CHT 耦合壁自动生成（TUI 里没有 GUI 的 Coupled Wall 勾选项）。
- 材料：`/define/materials/copy solid copper` + `/define/materials/copy fluid water-liquid`
  必须先执行；`/define/materials/change-create` 的 prompt 是 `material-name>`（裸提示符），
  随后依次是 `material name [..]`（空行保留名字）、`change Density?`→yes、
  `new method [constant]`、`value (in [kg/m^3])`、同理 Cp/导热/粘度、MW/膨胀/声速 no。
- 边界：solid/fluid cell zone 对话框除材料外可全用空行（默认值）；velocity-inlet 在
  energy on + laminar 时是 10 个答案（前 5 个空/默认，速度值，3 个空/默认，温度 K）；
  pressure-outlet 16 个；wall（heat-flux）18 个。空行在 journal 里表示“接受默认”，
  但**列表类 prompt 的空行会清空列表，必须用 `()` 结束**（report 的 surface-names、
  report-defs 等）。
- 报告曲线：`/solve/report-definitions/add <name> surface-areaavg` → 子菜单
  `surface-names`（zone 名，`()` 结束）→ `field <字段>` → `q`；
  `/solve/report-files/add <name>` 里 `report-defs` 指定定义、`()` 结束；
  `/solve/report-plots/add` 同理。**没有数据时 plot 会报
  “There is no data available for …”**——先初始化并迭代 1 步再 plot，
  窗口随后随迭代实时刷新；plot 显示必须 GUI 模式（`-g` 下不弹窗）。
- `AUTO` 单位/格式：scale 后 case 落盘约 588 MB（1.84M 多面体单元）；读取 case
  每次约 1.5–2 min；100 步 8 节点约 13 min（~8 s/步）。
- 求解时若出口有回流，会打印 “Reversed flow on … faces of pressure-outlet”；
  residual 收敛判据在 `/solve/monitors/residual/convergence-criteria`，逐方程给值
  （层流+能量 = continuity/x/y/z/energy 5 个）。
- `.trn` transcript 落在 Fluent 进程的 cwd；journal 里 `/file/write-case-data "前缀"`
  写 `前缀.cas.h5` + `前缀.dat.h5`。

## 软件包装（AutoSim.pyw / app/）

- 启动：首选双击 `AutoSim.vbs`（pythonw，全程无黑窗）；`AutoSim.bat` 是兜底（.bat 必然有一瞬间
  黑窗，Windows 限制）。窗口代码在 `app/gui.py`；`python -m app.gui` 也可。
- 两个输入表模板：`params.ntop.template.yaml`（nTop 部分，无 `geometry:` 段）与
  `params.fluent.template.yaml`（Fluent 部分，含运行步数）；`params.template.yaml` 保留为 CLI
  合并版（缺 case.yaml 时兜底）。输入 notebook 一律 bodies-only（几何在 notebook 里），
  `build` 只拼接网格/导出链；旧 `ntopbuild.py` 兼容路径已删除。
- 输出目录：界面可选；每个案例目录 `<输出目录>/<案例编号>/`，输入在 `input/`，
  生成物在 `01_params` … `06_result`。
- 参数表合并（`app/params.py`）：nTop 参数表先删掉已有的顶层 `fluent:` 段，保留其余所有段；
  Fluent 参数表取顶层 `fluent:` 到文件末尾拼上；再把 `case_id` 和 `input.template`
  改成 `input/<ASCII 化的原文件名>`。合并文本用 `core.cfg.parse` + `validate` 校验通过后才写
  `case.yaml`。本包没装 PyYAML，故用文本手术而非 YAML 序列化（不新增依赖）。
- 温度单位：`fluent.temperature_units: C` 时，setup journal 在 `read-case` 后先执行
  `/define/units/temperature c`（实测再执行 `/define/units/temperature` 会提示
  `units name ["C"]`）；之后对话框/报告文件/报告曲线/`solve.json` 的温度均为 °C，
  边界温度也按 °C 传入（40，而不是 313.15）。
- 衔接：`workflows/ntop_review.yaml` 里 `fluent_mesh` 的 `needs` 从 `screen` 改成
  `export_bv`——nTop 审核点“确认继续”并导出分组网格后，Fluent 半程自动开始。
- 运行步数：`fluent.solver.iterations`（模板默认 150）即求解迭代步数；
  `limits.max_iterations: 2000` 只是安全上限。
- AI 助手（`app/agent.py`）：provider 预置 deepseek / openai / anthropic / kimi / qwen /
  zhipu / custom。OpenAI 兼容走 `chat/completions`（可选 `reasoning_effort`）；Anthropic 走
  `/v1/messages`（可选 `thinking.budget_tokens`）。配置存 `app/agent_config.json`，
  窗口“API 设置 → 参数配置表”可编辑全部键（含 api_port / api_token / max_tokens /
  reasoning_effort），也可用环境变量。运行非 0 退出自动把“阶段 + 日志末尾”发给助手诊断；
  助手只给建议、不执行命令。
- 本地 REST 接口（`app/api.py`；窗口“对外接口”或 `python -m app.api` 启动）：
  `GET /health`、`GET /status`、`GET /log?tail=N`；`POST /run`（`ntop` 必填，另可给
  `ntop_params` / `fluent_params` / `out_dir` / `case_id` / `reuse`）、`POST /stop`、
  `POST /chat`。只监听 127.0.0.1，可选令牌（`X-AutoSim-Token` 头或 `?token=`），CORS 已开，
  其他 AI/脚本可直接编排 AutoSim。

## Fluent 排障（2026-11-27）

- 审查没保存边界 → 导出 .msh 只有 default_exterior（裸网格）。表现：`export_bv`
  事件 "no CFD Boundary blocks in the reviewed notebook; exporting bare cell zones"，
  mesh_report 的 boundary_names 为空，review_geom approval 的
  edited_during_review=[]。旧流程要求 nTop 窗口标题的 `*` 消失（Ctrl+S）；现在改为手动
  导出后**不要保存**，直接在 nTop 里计算两个导出节点刷新 .msh，再回审阅窗点“确认继续”
  （见文末“手动边界 + 手动导出”）。
- 裸网格跑 fluent_setup 会在 Fluent 内部失败于
  `Error: invalid command / Error Object: "velocity-inlet"`（没有该类边界 zone），
  之前要白等 2~3 分钟。现在 `_fluent_zones` 先按参数表校验所需 zone 名，
  缺失立即 SystemExit 并给出补救说明（加 CFD Boundary 或
  export.inject_boundaries: true）。
- 两段网格的 cell zone 可能同名（nTop 两个 FE Mesh 都叫 solid-2，append 后
  变成 solid-2 / solid-2.15）。因此 setup 不能用 FE 名字定位：先
  `fluent.probe_zones()`（read-case + /define/boundary-conditions/list）拿到
  真实 id/名字/单元数，用源网格 cell_count 区分 fluid/solid，再用 zone id
  写 journal（zone-type / solid / fluid / 各类 BC 全部用 id）。
  验证：v1 合并网格 setup 301 s 成功写 case；m3 裸网格立即报缺失 zone。

## 导出命名与默认注入（2026-11-27）

- 早期参数表 `export.inject_boundaries: true`：build 自动注入模板的 CFD 边界盒，
  块名 = Fluent zone 名（inlet / outlet1..4 / fluid-wall / solid-wall / heat）。
  后来默认改为 **false**（见文末“手动边界 + 手动导出”）：审阅时人工画块；true 只适合
  9×9×1 模板几何，粗网格（冒烟用例 2 mm）必须保持 false。
- 导出文件名跟随输入 notebook：`<输入名>-fluidmesh.msh` / `<输入名>-solidmesh.msh`
  （如 `input/geom.ntop` → `geom-fluidmesh.msh`、`geom-solidmesh.msh`）。
  `core/stages.py` 的 `mesh_names()`/`role_meshes()` 统一解析角色→文件，
  screen/fluent_mesh/fluent_setup/export_bv 都按角色找文件。
- 软件GUI运行日志乱码：子进程 stdout 走管道时 Python 用本地代码页（cp936）写，
  父进程按 UTF-8 解码 → 乱码。启动子进程时加 `PYTHONIOENCODING=utf-8`
  和 `PYTHONUTF8=1`（app/gui.py、app/api.py 的 `_child_env()`）。

## 多方案并行（2026-11-27）

- `app/runs.py`：RunManager 管理多个 `run.py` 子进程（每个方案一个进程树）。暂停/继续用
  ctypes 调 ntdll `NtSuspendProcess`/`NtResumeProcess` 挂起整棵进程树（nTop/ntopcl/Fluent
  一起停），停止用 `taskkill /PID <pid> /T /F`；进程树通过 Toolhelp32 (th32ParentProcessID)
  枚举；可用内存用 GlobalMemoryStatusEx。全部 ctypes，无 psutil 依赖。
- 内存保护：每 2 秒检查；可用内存 < `mem_min_free_mb`（默认 1024）且 ≥2 个方案在跑时，暂停
  **最后启动**的方案并发 notice（GUI 弹窗提示），其他方案继续；`pause_on_low_mem` 可关闭。
- GUI：运行列表（Treeview：案例/阶段/状态/已运行），选中行决定日志与暂停/继续/停止目标；
  “停止全部”才停所有方案（二次确认）。状态栏显示 运行中 / 暂停 / 可用内存。
- API（v1.1）：GET /status（汇总或 ?run=）、/runs、/log?run=；POST /run、/pause?run=、
  /resume?run=、/stop?run=（无 run = 停止全部）、/chat。子进程强制
  PYTHONIOENCODING=utf-8 / PYTHONUTF8=1（GUI 日志不再乱码）。
- 验证：fake 子进程测试暂停/继续/停止/自动暂停；GUI 集成测试（两方案 + 日志前缀 + 暂停/继续/停止）；
  API 冒烟（/health、/runs、/pause、/resume、/log、/stop、令牌 401）。

## 参数表去掉 cell 段（2026-11-27）

- 原因：输入的 nTop notebook 自带晶胞（lattice / cell）。旧版参数表的 `cell:` 段会在
  `build` 里通过 `set_cell_size()` 覆写 notebook 的矩形晶胞尺寸（smoke notebook 的
  0.4 mm 会被参数表改成 1.2/1.4 mm），存在“参数表影响 notebook”的隐患。
- 改动：`core/cfg.py` 把 `cell` 段改为可选且**忽略**（存在时给出警告）；`core/stages.py`
  不再把 `cell_size_mm` 传给 `ntopsplice.splice()`；`params.ntop.template.yaml`、
  `params.template.yaml`、`new_case.py` 模板、`cases/m3-1/case.yaml`、README §4/§10 均去掉
  cell 段。旧的 `cases/*/case.yaml` 若还留着 `cell:`，运行时会提示
  "cell section is ignored: ..." 并继续，不会报错。
- 验证：smoke notebook（晶胞 literal 981 = 0.4 mm）compose+build 后 `<输入名>.ntop`
  的 vector literals 与输入完全一致（927 = [15,4,15]、981 = [0.0004,0.0004,0.0004] 未变）；
  build.json 无 `cell_size_literals`；含 cell 的旧 case 仍能 build（警告可见）。
- 想改晶胞尺寸时：改输入 notebook 里的 lattice 块，而不是参数表。

## 边界条件默认留空 + 审查窗 / GUI 调整（2026-11-27）

- `export.inject_boundaries` 默认改为 **false**：build 不再自动注入模板的 CFD Boundary
  盒子，避免用 9×9×1 模板去套任意几何。`params.ntop.template.yaml`、`params.template.yaml`、
  `new_case.py` 模板、`cases/m3-1/case.yaml`、README §4/§5 已同步。
  流程固定为：ntop_run → review_geom 暂停并打开 nTop + 审查窗 → 在 FE Mesh 上画
  CFD Boundary 块（块名自由，需与 Fluent 参数表 zones 一致）→ 点「确认继续」→
  export_bv 导出 fluid/solid .msh → 自动进入 Fluent。
  （此流程后来改为“手动导出”，见文末“手动边界 + 手动导出”一节：不再 Ctrl+S，而是直接在
  nTop 里计算两个导出节点刷新 .msh，export_bv 只读结果。）
- 区域名匹配升级：`core/fluent.py` 的 match_zone_names 先精确匹配名字，再按角色归一化
  匹配（兼容旧命名 inlet-face / outlet-face1，也支持中文、数字等自由命名）；
  `core/stages.py` 的 _fluent_zones 同样先精确后角色，缺 zone 时提示“当前网格现有
  名字 + 去审查窗口加块 + 改 Fluent 参数表 zones”。
- 审查窗（`core/review.py`）不再显示产物 sha256 前 12 位，只显示文件名 / 大小 / 完整路径。
- GUI：默认窗口 1280x1060、minsize 1080x860；AI 面板的输入行和“思考强度”工具条改为
  从底部先 pack，PanedWindow 初始 sash 53%，打开即可看到对话输入框，不需要手动拉伸。

## 输出命名 + 进度窗（2026-11-27）

- 02_ntop 里的输出 notebook 现在跟输入文件同名：输入 `input/m3-1.ntop` → `02_ntop/m3-1.ntop`、
  ntop_run 变体 `m3-1_out356.ntop`（日志/ json 同理），导出用 `m3-1_export.ntop`。
  旧命名 case.ntop / case_out356.ntop 不再生成；已有的旧案例目录仍可正常读（review 的
  notebooks 查找按 `<输入名>_out*.ntop` 优先，再退回最新变体）。
- nTop 进度窗（core/progress.py + tools/progress_win.py）：
  - 标题 = `nTop 进度 — <案例名>`，正文第一行 `nTop 计算中…（<阶段>）`，下面显示案例名；
  - 关掉窗口不影响运行（进度只读 progress.json / 日志）；
  - AutoSim 运行列表里**双击某一行**会重新打开该案例最新的 progress.json 进度窗。
- 为什么改边界后 export 看起来“从头重跑”：nTop 保存 notebook 后，`-s` 的网格缓存失效，
  `export_bv` 必须重算网格链才能导出带分组边界的 .msh（实测 m3-1：Mesh_3 237 s + Mesh_2
  275 s ≈ 8 min）；前面的 intake/build/ntop_run 不会重跑。未修改的缓存 notebook 用 ntopcl
  复跑是可复用的（smoke 全步骤 ms 级，总 2.9 s）；我们用 ntopio 读-写一遍也不破坏缓存
  （saved_copy 复跑 3.35 s 全部命中）。

## 手动边界 + 手动导出，避免全链路重算（2026-11-27）

- 问题：旧流程“人工画边界 + 程序自动导出”里，nTop GUI 一保存 notebook，`-s` 网格缓存立即失效，
  `export_bv` 又在 GUI 外重跑导出，于是整条网格链重算（m3-1 实测 488.6 s）。用户真正想要的是：
  边界和导出都在 nTop 里手动完成，程序只读结果。
- `core/stages.py`：
  - `export_bv` 开头读 `export.manual_export`（默认 true）。true 时只确认 `approval_geom.json`
    存在且 approved，然后 `_export_manual()`：校验 `.msh`、刷新 `mesh_report.json` 的
    files/roles、写 `export_bv.json`（`mode=manual`、`rerun=null`），**不加载 notebook、
    不校验 notebook sha256、不调用 ntopcl**；false 时才走原来的自动重导出（保留 `mode=bare` /
    `mode=boundaries` 旧行为）。
  - 新增 `_export_targets()`（从 `build.json` 的 exports 得到 `03_mesh/<name>` 两个出口路径）、
    `_required_zone_names()`（Fluent 参数表要求的全部 zone）、
    `_check_manual_export(strict)`（读 `.msh` 尾部 zone 表；strict 时按角色归一匹配参数表 zones）、
    `_export_manual()`。
  - `review_geom` 的审阅文案改成手动流程：CFD Boundary 块 → 接到 `export_cfd_mesh` 的
    boundary 列表 → **直接在 nTop 里计算两个导出节点**（导出路径已在导出块里，无需另选）→
    不要 Ctrl+S（保存丢缓存）→ 点「确认继续」。
- `core/review.py`：审阅窗新增「导出出口」区，逐条显示 `.msh` 完整路径，并提供
  “复制全部路径 / 复制导出路径 / 打开导出目录”；点「确认继续」时先跑 `check()`，
  失败在窗内红字提示并二次确认（若强制继续，`export_bv` 仍会拒绝裸网格并提示重新计算导出
  节点，不会进入 Fluent）。
- 进度窗：`core/progress.py` 的 `main()` 新增 `keep`；打包版由 `app/main.py --progress` 重入
  （`AutoSim.exe --progress <json> --case … --stage … --keep`），`tools/progress_win.py`
  只服务源码模式。`_run_stream` 启动窗后先写一条「启动」进度，避免复用旧 `progress.json`
  的 `done=true` 让窗口秒关。
- GUI（`app/gui.py`）：并行运行列表加第 5 列「进度」（值为 `打开`/`—`）；双击行、
  点该列的“打开”、右键菜单“打开进度窗口”三者等效，取案例下 mtime 最新的 `progress.json`；
  重开做 1.5 s 去重；右键还有“打开案例目录/复制案例目录”。提示行同步更新。
- 参数/文档：`params.ntop.template.yaml`、`params.template.yaml`、`new_case.py` 模板的
  `export` 注释改为“无需 Ctrl+S，直接计算导出节点”；README §3/§4/§5/§7/§8/§10/§11 同步；
  `core/fluent.py` 缺 zone 的报错文案改为“先算导出节点刷新 .msh，再确认/重跑”。
- 验证：`py_compile` 全部改动文件通过；m3-1 现有 `.msh` 上
  `_check_manual_export(strict=True)` → ok，`_export_manual()` 写出 `mode=manual`；
  `run.py --case cases\m3-1 --only export_bv --force` 0.0 s（不再调 nTop）；GUI 构造冒烟
  （5 列、`_progress_cmd` 两分支）；`--progress --keep` 窗口存活。
- 回退：把 `case.yaml` 的 `export.manual_export` 改成 false，即恢复“审阅后程序自动重新导出”
  （会重算网格链，8 线程约 8 min）。

## 修复：并行运行列表空白 / 按钮失效 + 开始运行卡顿（2026-11-27 晚）

- 症状：点「开始运行」后「并行运行」表一直是空的，暂停/继续/停止/打开进度窗全灰；
  用户同时反馈输入参数表时界面卡顿。
- 原因：`_refresh_runs` 把 `RunManager.snapshot()` 返回的 dict 当对象用（`run.case_dir`）
  → AttributeError。异常从 `_launch` 和 `_drain` 抛出，`_drain` 末尾的 `after` 续排没有执行，
  进度轮询彻底停掉，列表和按钮再也不更新。
- 修复（`app/gui.py`）：
  - `run['case_dir']`；`_refresh_runs` 对单个案例的进度扫描加保护。
  - `_drain` 每轮 try/except/finally，单次刷新失败只记一行日志，下一轮继续。
  - `_progress_file` 加 2 s 缓存（点击行/按钮时 `fresh=True` 强制刷新）。
  - `_log` 超过 4000 行时只保留尾部 3000 行，避免文本控件越来越大。
  - `start()` 的 `compose_case` 移到后台线程，结果通过队列回主线程；生成期间禁用
    「开始运行」，界面不再整段卡住。
  - 文件选择框挂到主窗口，`initialdir` 用当前值所在的本地目录。
- 回归：GUI smoke 验证 5 列表格、按钮状态、单轮异常后轮询恢复、后台生成参数表
  （`start()` 立即返回，compose 完成后自动启动）；`py_compile` 全部通过。

### 2026-11-27 晚（补充）：界面异常日志

- `app/gui.py` 覆写 `report_callback_exception`：Tk 回调里未捕获的异常不再静默消失，会追加到
  `%LOCALAPPDATA%\AutoSim\gui_errors.log`，同时在运行日志打一行提示。
- `browse_file` / `browse_dir` 在打开/返回文件选择框时各写一行 `[浏览]` 日志，便于判断卡在
  系统对话框还是之后的处理。
- README §8 增加「界面像卡住、按钮点不动」「点浏览后没反应」两行排障。

### 2026-11-27 晚（补充）：停止 = 彻底终止（含后台窗口）

- 用户要求：停止选中 / 停止全部必须把该方案的所有后台进程一起终止；暂停中的方案也要能直接停止。
- `app/runs.py`：
  - `kill_process_tree(root)`：`taskkill /PID … /T /F` 之后逐个复查存活 pid 再补杀（暂停中的进程也能杀）。
  - `kill_processes_using(dirs)`：用 PowerShell `Get-CimInstance Win32_Process` 按命令行匹配案例目录
    （要求目录后有 `\` 或 `/`，所以 `m3` 不会误杀 `m3-1`），清掉管道结束但还留着的 nTop 审阅窗、
    Fluent GUI、进度小窗、残留 ntopcl；排除当前进程与 PowerShell 自己。
  - `stop()` / `stop_all()`：先杀进程树并把行状态置 `stopped`（暂停中的直接杀，不再先 resume），
    再在**后台线程**做一次后台进程清理（PowerShell 约 1.5 s，放 UI 线程会卡）。已结束的行点“停止”
    也会清理该案例遗留的后台窗口，日志写「后台清理完成：终止遗留进程 N 个」。
  - `close()`（关窗口/关软件）改为同步清理，保证关掉软件后不留后台进程。
- `app/gui.py`：停止按钮对选中行始终可用（跑完的行也能清理后台），停止全部只要有行就可用；
  确认框文案说明会终止进程树和后台窗口；`stop_selected/stop_all` 后立即刷新表格。
- 验证：暂停 → 停止后 0.6 s 内整棵树 pid 全部消失；停止后再起一个命令行指向案例目录的“假 nTop”
  会被后台清理线程杀掉；`m3-1` 的后台进程不会被 `m3` 的停止误杀；跑完的行点停止也能清掉遗留进程；
  stop_all 同时覆盖 paused/running/finished 三种行。

## 按角色识别边界条件（2026-11-27 晚，替代固定 zone 名单）

- 问题：几何每个案例都不同（加热面、入口/出口个数和名字都会变），旧审查按参数表固定
  zone 名（inlet/outlet1..4/fluid-wall/solid-wall/heat）核对，改名或数量变化就误报；
  m3 重新跑出的网格只有 `default_exterior`（裸网格），审阅停在 pending。
- 规则：入口 = `velocity-inlet`（含 mass-flow-inlet/pressure-inlet），出口 =
  `pressure-outlet`/`outflow`，加热面 = 名字含 heat/hot/heater/热/加热 的 `wall`
  （或参数表 `heat_face.zone` 兜底）；块名自由，数量不限。
- `core/stages.py`：
  - 新增 `_classify_boundaries(zone_table)`、`_boundary_inventory(ctx)`：对 `_export_targets`
    的每个 `.msh` 只读 64 KB 头 + zone 表尾，聚合 roles/per-file/bare/missing，生成中文
    detail 行（入口 N（名）；出口 N（名）；加热面 N（名）；其他壁面 N（名））。
  - `_check_manual_export` 重写（取代旧的固定名单逻辑）：缺文件 / 裸网格 / 缺入口或出口
    → False（硬错误）；缺加热面 → 提醒，strict（审阅窗）返回 False 让用户二次确认，
    非 strict（`export_bv`）继续且 Fluent 跳过加热面。
  - `_export_manual` 把 `boundary_roles` 写进 `20_mesh/mesh_report.json`（顶层 + 每文件）
    和 `10_ntop/export_bv.json`（另含 `reminders`）。
  - `_fluent_zones` 用同一个 inventory：无入口/出口直接 SystemExit 指路；加热面可缺；
    逐入口从 VKI 算 `inlet_areas`；深拷贝 fluent 参数并 patch `boundaries`（zones 改成
    真实 zone 名）与 `reports.definitions` 的 zones（inlet→全部入口、outlet→全部出口、
    heat→加热面；映射不到的定义丢弃）。
  - `review_geom` 手动文案改为“块名随意、按类型识别、不限数量”。
- `core/fluent.py`：`setup_journal` 入口/出口不再有默认名单，流量均分到所有入口、每个入口
  按自己的面积算速度；加热面可跳过；报告定义先解析/去重/跳过空定义，并过滤 mesh 里
  不存在的 zone。`prepare_case` 缺 zone 的报错改为按类型/名字识别、无需固定名称数量。
- 验证（真实解释器）：m3 → inventory 入口 0/出口 0/加热面 0、只有 `default_exterior`，
  strict check False 并列出缺入口/出口；m3-1 → 入口 1（inlet-face）、出口 4
  （outlet-face1..4）、加热面 1（heat-face），严格检查通过，`_fluent_zones` 的
  `inlet_areas`/报告映射正确；合成 zone 表（2 入口 + 3 出口 + heater-1）分类正确；
  `setup_journal` 生成 2 段 velocity-inlet、3 段 pressure-outlet，无加热面时跳过 wall
  热流与该报告；硬链接副本上 `_export_manual` 通过（mode=manual、`boundary_roles`、
  `reminders` 空）。
- m3 要能进 Fluent：在 nTop 里给两个 FE Mesh 建 CFD Boundary 块（入口块 kind=inlet、
  出口块 kind=outlet、加热面起名含 heat），接到对应 `export_cfd_mesh` 的 boundary 列表，
  重新计算 356/397 导出节点刷新 `03_mesh`，再点「确认继续」。入口/出口数量、名字都不用
  改参数表。

## 2026-11-30 整理与安装包

- 删除了 `__pycache__`、`selftest/smoke` 的运行产物（01_params…06_result），
  自检目录只保留 `case.yaml` 和 `input/geom.ntop`。
- 删除了未接入的旧代码：`core/journal.py`、`core/fluentdrive.py`、`core/post.py`，
  以及 `stages.fluent_probe / fluent_solve / fluent_post`（它们依赖的
  `fluent.probe` / `fluent.solve_any` 早已不存在，属于不可用的死代码）。
  `core/plot.py` 保留：`report` 阶段用它生成 `report.html` 图表。
- 安装包改为 **单文件 C# 引导安装器**（不再要求 Inno Setup / 7-Zip）：
  `packaging/installer/boot.cs` 用 `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe`
  编译，把 `payload.zip`（`build/installer/stage` 的压缩包）作为资源嵌入；运行时显示
  进度窗、解压到临时目录、执行 `install.ps1`，结束后删临时目录。
  `packaging/build_installer.ps1` 生成 `dist/AutoSim-Setup-<版本>.exe` 与
  `dist/AutoSim-<版本>-portable.zip`；安装到 `%LOCALAPPDATA%\Programs\AutoSim`，
  创建开始菜单/桌面快捷方式，注册 HKCU 卸载项；升级/卸载保留 `%APPDATA%\AutoSim`
  里的 AI/API 配置。
- 为什么不用 7-Zip SFX：`7z.sfx`（19.00）没有 manifest，而且只要在末尾带 SFX 配置，
  Windows 的 UAC “installer detection” 就会把 `*Setup*.exe` 当作安装程序要求提权
  （CreateProcess 返回 740，Start-Process 报 canceled by user）。给 sfx 副本嵌入
  asInvoker manifest 后不再要求提权，但 7z.sfx 按文件映像大小定位配置，嵌入后配置
  偏移改变、SFX 不再识别配置，退回“选择解压路径”的默认对话框。因此改用 csc +
  `/win32manifest:asinvoker.manifest` 的引导 EXE：manifest 由编译器写入，UAC 不
  触发，配置和载荷完全可控。
- 安装脚本在 `packaging/installer/`（boot.cs、asinvoker.manifest、install/uninstall
  + 安装说明）；构建前先跑 `packaging/build_exe.ps1`。命令行可用环境变量
  `AUTOSIM_INSTALL_DIR` / `AUTOSIM_NO_SHORTCUTS` / `AUTOSIM_NO_LAUNCH` 做无交互安装测试。
- 验证：安装器 6.3 s 完成、exit 0、无 UAC，安装目录含 AutoSim.exe 与卸载脚本；安装后
  的 EXE `--api` 的 `/health` OK、`--cli` 可运行；卸载后目录清空。
- 打包内容不含 `cases/`（用户数据）与本地 `app/agent_config.json`（含 key）。