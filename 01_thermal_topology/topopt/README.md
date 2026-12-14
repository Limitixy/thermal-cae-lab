# 可运行示例：二维热传导拓扑优化

```bash
pip install numpy pillow
python simP_heat.py
```

- 100 × 50 个 Q4 单元（5000 个），均匀体热源，左右两边定温。
- SIMP（p=3）+ 密度过滤（r=2.5）+ OC 更新，体积分数 0.40，120 次迭代。
- 本机实测：**柔度 1.0416e+09 → 2.7759e+08（降 73.3%）**，体积分数 0.400，输出 `topopt_result.png`。

这不是项目代码。项目里是 nTop 隐式几何 + Fluent 三维 CHT；这里保留的是同一套「目标函数—敏度—过滤—更新—验收」的骨架，缩到几十秒能跑完，方便面试时现场演示。

文件：`simP_heat.py`（约 120 行）、`topopt_result.png`（输出）。
