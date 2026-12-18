# 机械文件（板卡与结构件）

给板厂、结构件厂和结构工程师用的机械文件，全部由 `make mech` 生成（`tools/mech.py`），
板卡部分来自 `routed/` 的 KiCad 工程，结构件部分来自 `case/` 的 OpenSCAD 模型。

## 板卡（六块）

| 文件 | 内容 | 格式 |
|---|---|---|
| `<板名>.step` | 板卡 3D 模型，含元器件（KiCad STEP 导出，毫米） | STEP AP214 |
| `<板名>-outline.dxf` | 板框与板边开槽（KiCad 的 `Edge.Cuts` 层），毫米 | DXF (AC1018) |

板名：`uno_capture`（捕获板）、`uno_compute`（计算板）、`uno_som`（核心板框）、`uno_adp_hdmi`、
`uno_adp_gmsl`、`uno_adp_gmsl12`（三块摄像头转接板）。外形尺寸见各板 `kicad/` 下的工程文件与
`量产差距清单.md`。注意：核心板模块（IMDT QCS8550）为客供，STEP 中为占位模型，以模块原厂 3D 为准。

## 结构件（外壳）

| 文件 | 内容 |
|---|---|
| `uno_case.step` | 标准外壳，全部制造件各为一个命名实体（half_a / half_b / lid / fan_guard），不含风扇（外购件） |
| `uno_case_ai.step` | 带 AI 加速卡底座的外壳，同上，另有 door（门板） |
| `uno_case-outline.dxf`、`uno_case_ai-outline.dxf` | 合盖状态的顶视外形轮廓（2D 投影） |
| `uno_case-half_a.dxf`、`-half_b.dxf`、`-lid.dxf`、`-fan_guard.dxf`、`uno_case_ai-door.dxf` | 各零件顶视 2D 轮廓 |

外壳外形尺寸：67.3 × 43.7 × 36.6 mm（标准），带 AI 卡尺寸见 `case/README.md`。可打印件另有
`case/` 下的 STL 文件（`half_a`、`half_b`、`lid`、`fan_guard`、`door`）。

## 关于 .dwg

仓库不直接提供二进制 `.dwg`：生成环境里没有可写 DWG 的工具（DWG 是 Autodesk 的私有格式，
开源工具只能读不能写）。这里给出的 `.dxf` 是 AutoCAD 的标准交换格式，AutoCAD、中望、浩辰、
FreeCAD、KiCad 等都能直接打开，并在 AutoCAD 中“另存为 .dwg”即可；如需 DWG 交付，
在任意 CAD 里打开对应 DXF 另存即可得到原生 DWG，几何与图层完全一致。

## 重新生成

```sh
make mech    # 需要 KiCad 10（kicad-cli）和 docker 镜像 uno-scad（结构件 DXF 投影用）
```

没有 docker 时跳过结构件 DXF（保留现有文件），板卡 DXF/STEP 与外壳 STEP 仍会重新生成。
