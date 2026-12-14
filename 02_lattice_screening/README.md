# 02 · 晶胞筛选（TPMS）

> 3 mm 见方的换热单元，报出四个候选，客户做实验挑一个。
> 我的工作是**先把 230 个几何筛到 4 个，再让数据说话**。

## 技术栈

| 层 | 用到的东西 |
|---|---|
| 几何生成 | 隐式场（SDF）抽样、gyroid / diamond TPMS、参数化壁厚 |
| 批量计算 | Python 批处理、STL 导出、目录规范（cases / configs / runs） |
| 仿真 | Fluent 探针计算（压降、热性能），同一工况下横向比较 |
| 选型 | FoM = 0.30 × 压降项 + 0.70 × 热性能项，加权排序 |
| 数据 | catalog.csv、members.jsonl、INDEX.md 的元数据契约 |

## 图

**① 隐式场三向切片（脚本输出）**

![切片](slices.png)

**② 同一隐式场、两个壁厚阈值**

![TPMS 对比](figures/02_tpms_compare.png)

**③ 归档体积：原始 vs 压缩后**

![归档体积](figures/03_archive_size.svg)

## 工作流

```
参数化隐式场 → 批量采样/切片 → STL 导出 → 几何检查
      → 同工况 Fluent 探针 → FoM 排序 → 交给客户做实验
```

关键点不是「生成得多」，而是**口径统一**：同一入口条件、同一网格策略、同一统计面，否则 230 个结果不可比。

## 我做了多少

- 晶胞量级 **3 mm**、翅片区 9×12×3 mm，gyroid 与 diamond 两类 TPMS，SDF 建模。
- 批量生成 **230 个** 3 mm FoM 试件 STL、**111 个** 阵列 STL，**180 组** Fluent 探针结果。
- 归档：完整晶胞数据 69 个条目（含 40 个嵌套 zip），几何 13.2 GB → 3.3 GB、阵列 4.1 GB → 1.8 GB、FoM 1.0 GB → 0.28 GB；网格 10.6 GB 直接删（可重做）。
- 结论：3 mm 以下 TPMS 在 0.15–0.2 mm 特征尺度上收益有限，被采纳为「**晶胞只作第三档方案**」的产品决策。

## 复现

```bash
pip install numpy pillow
python gyroid_sdf.py
```

- 96³ 采样，输出 `slices.png`（gyroid 三向中截面）。
- 本机实测：`gyroid porosity 0.500, area/volume 1.168`、`diamond porosity 0.500, area/volume 1.181`（单位：1/晶胞长度）。

## 踩过的坑

1. **面积/体积比不是越高越好**：比表面积大 → 换热好，但压降与堵塞风险同步上升，FoM 的 0.30/0.70 权重就是为这个折中服务的。
2. **嵌套 zip 的元数据必须先落盘**：40 个内层包，先抽 members.jsonl 再解压，否则重名文件互相覆盖。
3. **网格是最大成本项**：10.6 GB 网格删掉后可以重做，几何与参数表不能删——这是「什么该留」的判断。
4. **不要用「最优晶胞」这种词**：同工况下只有排序，没有全局最优；客户实验才是最终裁判。

## 目录

```
02_lattice_screening/
├── README.md
├── gyroid_sdf.py            可运行的隐式场采样示例
├── slices.png               脚本输出
└── figures/                 对比图与归档图
```
