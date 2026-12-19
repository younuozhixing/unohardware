# 机械文件（板卡与结构件）

给板厂、结构件厂和结构工程师用的机械文件，全部由 `make mech` 生成（`tools/mech.py`），
板卡部分来自 `routed/` 的 KiCad 工程，结构件部分来自 `case/` 的 OpenSCAD 模型。

## 板卡（六块）

| 文件 | 内容 | 格式 |
|---|---|---|
| `<板名>.step` | 板卡 3D 模型，含元器件（KiCad STEP 导出，毫米） | STEP AP214 |
| `<板名>-outline.dxf` | 板框与板边开槽（KiCad 的 `Edge.Cuts` 层），毫米 | DXF (AC1018) |
| `<板名>-outline.dwg` | 同一板框的 DWG 版（由上面的 DXF 转换，几何相同，图层 `Edge.Cuts`） | DWG R2000 (AC1015) |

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

以上每个 `.dxf` 旁边都有一个同名的 `.dwg`（`uno_case-outline.dwg`、`uno_case-half_a.dwg` 等），
内容与对应 DXF 相同。

外壳外形尺寸：67.3 × 43.7 × 36.6 mm（标准），带 AI 卡尺寸见 `case/README.md`。可打印件另有
`case/` 下的 STL 文件（`half_a`、`half_b`、`lid`、`fan_guard`、`door`）。

## 关于 .dwg

`.dwg` 是真正的二进制 DWG（AutoCAD R2000，文件头 `AC1015`），不是改后缀的 DXF。它们由同目录的
`.dxf` 用 GNU LibreDWG 的 `dxf2dwg` 转换而来（`dxf2dwg --as r2000`），所有 CAD（AutoCAD 2000
及以后、中望、浩辰、FreeCAD、DraftSight 等）都能直接打开；R2000 是兼容性最好的一档。DXF 与
DWG 内容一一对应，若某个软件对 DWG 的显示有疑问，以 DXF 为准（两者几何与图层相同，已用
`dwg2dxf` 回转核对线段/圆弧数量与坐标）。

两点说明：
- 外壳件的 DXF 来自 OpenSCAD 的 `projection()`，原文件没有 HEADER/TABLES 段，转换前由
  `tools/mech.py` 补一个最小的 R12 头（图层 `0`）；板卡 DXF 来自 KiCad（图层 `Edge.Cuts`），直接转换。
- 单位是毫米，与 DXF 一致；DWG 本身不带单位标记，导入时按毫米处理。

## 重新生成

```sh
make mech    # 需要 KiCad 10（kicad-cli）、docker 镜像 uno-scad（结构件 DXF 投影用）和 dxf2dwg（GNU LibreDWG）
```

没有 docker 时跳过结构件 DXF（保留现有文件），板卡 DXF/STEP 与外壳 STEP 仍会重新生成；没有
`dxf2dwg` 时跳过 DWG（保留现有文件），其余照常。LibreDWG 可从 https://ftp.gnu.org/gnu/libredwg/
下载源码，`./configure --disable-shared --enable-static && make` 后把 `programs/dxf2dwg` 放进 PATH
（或用环境变量 `DXF2DWG` 指定路径）。
