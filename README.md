# Bridge BIM Toolkit

桥梁 BIM 的通用几何与协调检查工具。离线模块可生成棱柱网格、检查钢筋中心线、筛查预埋杆与钢筋的净距。Revit 模块提供内存实体和曲线构造函数。示例全部采用虚构数据。

## 离线运行

Python 3.10+，在仓库目录执行以下命令。

```sh
python -m pip install -r requirements.txt
python rebar.py example.json --clearance 3 --chord 0.1
python -m unittest -v
```

[示例输入](example.json) 使用统一的毫米坐标系。`bars` 每根钢筋要有唯一 uid、直径和有序折线点或连续直线／三点圆弧。`rods` 以两端轴心 a、b 和半径 r 表示直杆。脚本会检查重复编号、非有限值、曲线连续性、退化圆弧及内弯直径。圆弧内弯直径来自几何计算，规范校核由使用者负责。

默认阈值为 0 mm。示例第一对轴线相距 10 mm，两半径之和为 14 mm，筛查结果为 −4 mm。把阈值改为 3 mm 时还会列出第二对圆弧附近的候选。算法先筛包围盒，再求有限线段的最短距离。圆弧近似按弦高控制，`lower_bound_mm` 对圆弧额外扣除弦高容差。杆端按半球包络考虑。这里只比较杆和钢筋，不含连接件、保护层或钢筋之间的检查。请在实际模型中复核候选。

## 截面预览

```python
from pathlib import Path
from mesh import MeshComponent, add_prism, write_obj, write_glb

part = MeshComponent("deck")
add_prism(part, [(-600, 0), (600, 0), (500, 150), (-500, 150)], 0, 900)
write_obj([part], Path("output/deck.obj"))
write_glb([part], Path("output/deck.glb"))
```

输入为简单无孔 XY 多边形，末点无需重复，沿 +Z 拉伸。预览采用 Y 向上，OBJ 单位为毫米，GLB 为米。导出函数会覆盖同名文件。与 Revit 的 Z 向上坐标对接时需显式转换轴向和原点。

## Revit / Dynamo

在支持 PythonNet3 的 Dynamo for Revit 中检查并手动运行 [TubeVolume.dyn](TubeVolume.dyn)。它内嵌 [revit_geometry.py](revit_geometry.py)，以外半径 30 mm、内半径 24 mm、长度 500 mm 的圆管对比实体与解析体积，输出单位 mm³。节点不启动事务，不写入模型。

- `section_loop` 和 `extrude` 用于带圆角的 XZ 截面和拉伸。几何输入以毫米计，Revit API 使用内部英尺。
- `make_solid` 支持 cylinder、tube、plate、profile 和 mesh。板件使用 polygon、vector 和可选 holes。型钢支持 RECT、RHS、CHS、I 和 ANGLE。可通过 clips 和 cuts 控制裁切。
- `rebar_curves` 将离线校验后的钢筋曲线转换为 Revit API 曲线。创建原生钢筋前还需确定宿主、钢筋类型和弯曲规则。

本工具未包含具体工程尺寸、原生模型 ID、自动写入或批量修正流程。测试覆盖离线计算和图文件结构。使用前需在目标 Revit 与 Dynamo 版本验证兼容性。结果仅供协调复核，不可直接用于施工或下料。

