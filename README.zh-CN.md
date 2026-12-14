# thermal-cae-lab（中文说明）

**可直接运行的散热器 / CFD / 拓扑优化示例集**，面向金属增材制造的液冷冷板。

不需要商业软件授权就能跑：克隆 → `pip install -r requirements.txt` → 两条命令，得到一张拓扑优化散热器、一套 TPMS 晶胞生成器和一份完整的仿真自动化源码。

[English README](README.md) · [索引](INDEX.md) · [哪些没放、为什么](INVENTORY.md)

## 这个仓库解决什么问题

给 700 W 级芯片设计铜冷板，意味着几百次几何、网格、边界条件的迭代；这些过程通常不可见、不可复现。本仓库把工业流程里**可复用的核心**拆成可以直接读、直接跑的小块：

- **2D SIMP + OC 拓扑优化器**：密度过滤、伴随敏度、体积约束，一个文件读完
- **TPMS 晶胞生成器**：gyroid / diamond 的 SDF 实现，支持孔隙率控制与中截面可视化
- **AutoSim 完整源码**：nTop → Fluent 九阶段自动化流水线，附 Windows 便携包
- **验收清单**：几何门与数值门，来自真实产线迭代
- **5 MPa 承压校核**：方法说明与结果图

这里没有客户名称、专有几何、个人隐私数据。

## 快速开始

```bash
git clone https://github.com/Limitixy/thermal-cae-lab.git
cd thermal-cae-lab
pip install -r requirements.txt

python 01_thermal_topology/topopt/simP_heat.py   # 输出 topopt_result.png
python 02_lattice_screening/gyroid_sdf.py        # 输出 slices.png 与孔隙率
```

## 可复现结果

| 算例 | 设置 | 结果 |
|---|---|---|
| 2D 散热器拓扑 | 3200 个 Q4 单元、40% 体积分数、100 次 OC 迭代 | 柔度 **4.266e8 → 1.333e8（−68.8%）** |
| Gyroid 晶胞 | 1 个单胞、96³ 采样、50% 孔隙率阈值 | 孔隙率 **0.500**、面积/体积 **1.168** |
| Diamond 晶胞 | 同上 | 孔隙率 **0.500**、面积/体积 **1.181** |

## 目录

| 目录 | 内容 |
|---|---|
| `01_thermal_topology/` | 拓扑优化器（SIMP + OC）、审阅图、方法说明 |
| `02_lattice_screening/` | TPMS 生成器与晶胞对比图 |
| `03_simulation_autosim/` | AutoSim 源码（56 文件，7.6k 行）+ 便携包 |
| `04_pressure_fea/` | 5 MPa 承压校核：图 + 方法 |
| `05_ai_workflow/` | 多 LLM 编排、会话统计、可复用 Skill |
| `notes/` | 工程经验：为什么几何门要早于网格、可打印性约束 |

## 边界

这是**方法作品集**，不是公司项目的搬运：不含个人信息、客户名称、专有 CAD/网格、生产参数文件。缺什么、为什么缺，见 [INVENTORY.md](INVENTORY.md)。

## 许可

MIT，见 [LICENSE](LICENSE)。
