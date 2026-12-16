"""设计令牌 + 全局 QSS —— 视觉语言移植自 `litearm-studio`。

## 出处

`litearm-studio` 是 React + Tailwind + shadcn 的前端，它的视觉语言落在
`src/styles/index.css` 的两组 CSS 变量上：

1. **shadcn 核心令牌**（`--background` / `--card` / `--border` / `--primary` …）。
   亮色是 `oklch(...)`，已换算成 sRGB hex 落在本模块。
2. **LiteArm 业务令牌**（`--app-bg` / `--ink*` / `--line*` / `--ok|warn|danger` 三态色）。
   这套**才是** `features/**` 里实际在用的主体（亮/暗本来都是 hex）。

## 换算基准与缩放

studio 的 `html { font-size: clamp(13px, 1.522vh, 36px) }` 在参考视口 **1920×1080**
下给出 **1rem ≈ 16.44px**；studio 源码里写的 px 值就是按这个基准调的。
本模块把它们按**设计 px** 写下来，再由 `px()` 在启动时乘一个全局系数 `SCALE` ——
等价于 studio 的流体根字号，只是 Qt 没有 rem，只能自己乘：

- 设计缩放（设备像素口径）= `clamp(0.79, 屏幕高度 / 1080, 2.19)`，上下限逐字取自
  studio 的 `clamp(13px, 1.522vh, 36px)` 换算（13/16.44 = 0.79、36/16.44 = 2.19）；
  `SCALE` 是它再除以 `devicePixelRatio()` —— Qt 已经把逻辑 px 乘过一次 dpr 了；
- 1920×1080 上 `SCALE = 1.0` ⇒ 所有尺寸与设计稿**逐像素一致**（回归测试钉住）；
- 720p 落到下限 0.79、4K 是 2.0 —— 与 studio 在同样分辨率下的观感一致。

⚠ **凡是成为界面尺寸的数字都要过 `px()`**（字号走 `sans()`/`mono()`，圆角走
`rad()`，布局里的边距/间距也要）。漏一处不会报错，只会在换分辨率时和别处对不上。
⛔ 别在调用点自己再乘 `SCALE` —— 二次缩放就是这么来的。

## ⚠ studio 自己就是硬编码、不跟主题的

- **大 STOP 按钮**：渐变 `#f0424a → #d5262e`、阴影 `rgba(213,38,46,.30)`
  （`StopButton.tsx:21-22`）——亮暗同色。

⛔ **不要**把它改成跟随主题：那会偏离设计稿。
⚠ studio 的**左侧导航栏**（`RailNav.tsx`：底 `#141b26` / hover `#222c3a` /
选中 `#2a3444` / 文字 `#8b97a6`）**本仓不做了** —— 用户裁决去掉整条导航，
那五个令牌已一并删除。

## ⚠ 已知的 Qt 落差（studio 有、这里做不到 1:1）

- studio 的卡片描边走 `ring-1 ring-foreground/10`（**box-shadow**，不占布局）；
  QSS 没有 ring ⇒ 只能用 `border`，并靠 `box-sizing`/内边距抵消那 1px。
- studio 的分段控件选中项靠 `box-shadow: 0 1px 2px rgba(16,24,40,.1)` 浮起、**无描边**；
  Qt 的 QSS 也不支持 `box-shadow` ⇒ 见 `cards.SegmentedControl` 用
  `QGraphicsDropShadowEffect` 补，或退化为一根极浅的描边。
"""
from __future__ import annotations

import math
import os
from typing import Dict, Tuple

__all__ = [
    "C", "FONT_SANS", "FONT_MONO", "RADIUS", "JOINT_COLORS", "joint_color",
    "sans", "mono", "qss", "TOKENS",
    "REFERENCE_HEIGHT", "SCALE_MIN", "SCALE_MAX", "SCALE", "scale",
    "scale_for", "init_scale", "px", "rad", "screen_size", "window_size",
]

# ────────────────────────── 全局缩放 ──────────────────────────
#: 设计基准高度 —— studio 参考视口 1920×1080 的那一维。
#: ⚠ 只跟**高度**，不混宽高：面板是按高度排的，多出来的高度会全压到底部面板上
#: （studio issue #45 / PR #46 的结论，换算到本仓三列纵向滚动的版式同样成立）。
REFERENCE_HEIGHT = 1080.0
#: 缩放系数的上下限，逐字取自 studio 的 `clamp(13px, 1.522vh, 36px)`：
#: 13/16.44 = 0.79（再小字就看不清）、36/16.44 = 2.19（更大没有意义）。
SCALE_MIN, SCALE_MAX = 0.79, 2.19
#: 环境变量覆盖（`--ui-scale` 也是写它）。值是**设备口径**：1.0 = 设计尺寸，
#: 与桌面自己的缩放无关（`init_scale()` 会再除以 dpr）。
SCALE_ENV = "LITEARM_TELEOP_UI_SCALE"

#: 当前生效的缩放系数。`run()` 在建窗口**之前**调 `init_scale()` 定下来；
#: 离屏测试直接构造窗口时保持 1.0 ⇒ 与设计稿逐像素一致。
SCALE = 1.0

#: 屏幕可用区域（逻辑 px）。`init_scale()` 之前给一个足够大的默认值，
#: 这样不初始化就构造窗口（测试）不会被夹小。
_SCREEN_SIZE: Tuple[int, int] = (3840, 2160)


def scale() -> float:
    """当前缩放系数。⚠ 给**绘制期**（`paintEvent`）用 —— 那时 `px()` 已按
    `SCALE` 定死，但字体的磅值/画笔宽度要浮点，不能取整。"""
    return SCALE


def scale_for(height: float, dpr: float = 1.0) -> float:
    """屏幕高度 + 设备像素比 → **设备像素口径**的缩放系数。

    返回值是"设计 px 对应多少设备 px"：`clamp(高度 × dpr / 1080, 0.79, 2.19)`。
    ⚠ 为什么乘 `dpr`：桌面的缩放（GNOME 200%、Wayland scale）已经让 Qt 把逻辑
    px 乘了一遍 dpr；如果不把上下限也换算到设备口径，1080p 面板开 200% 时可用
    高度只剩 540，会被 0.79 的地板抬到 1.58 倍 —— 比设计大，而且 --ui-scale 的
    "1.0 = 设计尺寸"也就无从谈起。乘上 dpr 后：1080p@200% ⇒ 1.0、4K@200% ⇒ 2.0。
    """
    try:
        h = float(height)
        r = float(dpr)
    except (TypeError, ValueError):
        return 1.0
    if not math.isfinite(h) or not math.isfinite(r) or h <= 0 or r <= 0:
        return 1.0
    return max(SCALE_MIN, min(SCALE_MAX, h * r / REFERENCE_HEIGHT))


def px(v: float) -> int:
    """设计 px → 本机 px。**所有界面尺寸都要过这里**（见模块 docstring）。

    `v <= 0` 原样给 0（显式表达"不要这个尺寸"）；正数至少 1，免得 0.79 档上
    1px 的描边被四舍五入掉。
    """
    f = float(v) * SCALE
    if f <= 0:
        return 0
    return max(1, int(round(f)))


def rad(key: str) -> int:
    """圆角令牌（`RADIUS` 里存的是设计值）→ 本机 px。"""
    return px(RADIUS[key])


def screen_size() -> Tuple[int, int]:
    """屏幕**可用区域**（逻辑 px，扣掉任务栏/面板）。窗口尺寸用它夹住。"""
    return _SCREEN_SIZE


def window_size(width: float, height: float) -> Tuple[int, int]:
    """设计窗口尺寸 → 缩放后、并**夹到屏幕可用区域**里的尺寸。

    ⚠ 只夹不放大：设计窗口装得下就原样用（用户自己拉大拉小），装不下才贴边
    （`run()` 见尺寸顶到屏幕就转 `showMaximized()`）。
    """
    sw, sh = _SCREEN_SIZE
    return (min(px(width), sw), min(px(height), sh))


def init_scale(app) -> float:
    """按屏幕可用高度定 `SCALE`（或在设了 `$LITEARM_TELEOP_UI_SCALE` 时用它）。

    ⚠ 必须在**构造任何控件之前**调：px 是在构造时算进 QSS 与布局的。
    ⚠ 拿不到屏幕（无头环境）就保持 1.0，不猜。
    """
    global SCALE, _SCREEN_SIZE
    screen = app.primaryScreen() if app is not None else None
    #: ⚠ 两套尺寸各管一件事：
    #:   · **全屏高度**（`geometry()`）定系数 —— 1080p 桌面的任务栏不该把设计基准
    #:     从 1080 拉到 1053，那会让"1920×1080 上逐像素一致"变成 0.975；
    #:   · **可用区域**（`availableGeometry()`）夹窗口 —— 窗口不能压到任务栏底下。
    geo = screen.geometry() if screen is not None else None
    avail = screen.availableGeometry() if screen is not None else None
    # ⚠ 屏幕尺寸**无条件**记下来，哪怕系数是覆盖值 —— 否则 `--ui-scale 1` 在小屏上
    #   会把窗口又放回 1560×980，照样伸到屏幕外。
    if avail is not None:
        _SCREEN_SIZE = (max(1, avail.width()), max(1, avail.height()))
    dpr = 1.0
    if screen is not None:
        try:
            dpr = max(1.0, float(screen.devicePixelRatio() or 1.0))
        except (TypeError, ValueError):
            dpr = 1.0
    raw = os.environ.get(SCALE_ENV, "").strip()
    if raw:
        # ⚠ 覆盖值是**设备口径**（1.0 = 设计尺寸，与桌面缩放无关）⇒ 再折成逻辑系数。
        try:
            effective = float(raw)
        except ValueError:
            effective = 1.0
        if not math.isfinite(effective):
            effective = 1.0
        SCALE = max(0.25, min(4.0, effective)) / dpr
        return SCALE
    SCALE = scale_for(geo.height(), dpr) / dpr if geo is not None else 1.0
    return SCALE

# ────────────────────────── 颜色令牌 ──────────────────────────
#: 键名刻意与 studio 的 CSS 变量同名（去掉 `--`、`-` 换 `_`），便于逐条对账。
C: Dict[str, str] = {
    # ── 外壳与卡片（shadcn 那组，oklch → sRGB）──
    "background": "#ffffff",
    "foreground": "#0a0a0a",
    "card": "#ffffff",
    "card_foreground": "#0a0a0a",
    "primary": "#171717",            # oklch(0.205 0 0)
    "primary_foreground": "#fafafa",  # oklch(0.985 0 0)
    "secondary": "#f5f5f5",          # oklch(0.97 0 0)
    "secondary_foreground": "#171717",
    "muted": "#f5f5f5",
    "muted_foreground": "#737373",   # oklch(0.556 0 0)
    "destructive": "#e7000b",        # oklch(0.577 0.245 27.325)
    "border": "#e5e5e5",             # oklch(0.922 0 0)
    "input": "#e5e5e5",
    "ring": "#a1a1a1",               # oklch(0.708 0 0)

    # ── LiteArm 业务令牌（亮色，本来就是 hex）──
    "app_bg": "#f6f7f9",             # 应用外壳底色（卡片比它亮 ⇒ 浮起）
    "ink": "#17212f",                # 最强文本：标题、关键数值
    "ink_strong": "#3c4a5c",         # 次级标题、按钮文字
    "ink_muted": "#46596f",          # 正文次要文本
    "ink_soft": "#5d6b7d",           # 三级文本
    "ink_subtle": "#6b7787",         # 非激活态文本
    "ink_faint": "#9aa6b6",          # 占位、禁用、图表刻度
    "ink_ghost": "#b3bcc8",          # 更弱的禁用态文本
    "line": "#e4e9f0",               # 标准描边
    "line_strong": "#c3cbd6",        # 强调描边、未选中的开关
    "line_soft": "#f1f4f9",          # 极轻分隔线 / 内嵌底色
    "hover": "#f4f7fb",              # 行悬浮底色
    "seg_active": "#ffffff",         # 分段控件当前项底色（比轨道亮）
    "chip": "#17212f",               # 深色胶囊底
    "chip_fg": "#ffffff",            # 深色胶囊文字
    "chip_muted": "#46596f",         # 深色胶囊次要描边
    "info": "#2563eb",
    "info_soft": "#eaf2ff",
    "info_line": "#cddcfa",
    "ok": "#137a44",
    "ok_soft": "#eaf7ef",
    "ok_line": "#c6e9d3",
    "warn": "#8a6410",
    "warn_soft": "#fff7e2",
    "warn_line": "#f2c86b",
    "danger": "#c62b30",
    "danger_soft": "#fdecec",
    "danger_line": "#f3c9ca",

    # ── ⛔ 硬编码、不跟主题 ──
    # ⚠ 原来这里还有一组 `rail_*`（studio 左导航栏那套 `#141b26`/`#222c3a`/`#2a3444`/`#8b97a6`）。
    #   2026-09-29 用户裁决去掉左侧导航栏 ⇒ 那五个令牌**已随 RailNav 一起删除**，
    #   ⛔ 别再加回来（没有使用者的令牌就是死代码）。
    "stop_top": "#f0424a",           # StopButton 渐变上端
    "stop_bottom": "#d5262e",        # 渐变下端
    "amber": "#f5a524",              # 警告圆点（studio 多处硬编码）

    # ── 图表（studio MetricsPanel 的口径）──
    "chart_grid": "rgba(128,138,150,0.16)",
    "chart_axis": "rgba(128,138,150,0.3)",
    "chart_tick": "#9aa6b6",
}

#: 关节配色 —— 逐字抄 `studio/src/lib/colors.ts:2`。
#: ⚠ **不是轴数上限**：第 8 个轴起从头循环（`jointColor` 取模）。
JOINT_COLORS = ["#e5484d", "#3b82f6", "#12a150", "#a855f7",
                "#f5a524", "#06b6d4", "#ec4899"]


def joint_color(i: int) -> str:
    """第 `i`（0 起）个轴的颜色。照 `colors.ts:11-13` 取模循环。"""
    return JOINT_COLORS[i % len(JOINT_COLORS)]


# ────────────────────────── 字体 ──────────────────────────
#: studio 写的族链是 `system-ui → PingFang SC → HarmonyOS Sans SC → Microsoft YaHei`。
#: 本机（Linux）前三个都没有，能命中的是 **Noto Sans CJK SC** —— 把它接在链尾，
#: 这样在 mac/Windows 上仍然是原设计字体，在本机也不会掉到无衬线兜底。
FONT_SANS = ('"PingFang SC", "HarmonyOS Sans SC", "Microsoft YaHei", '
             '"Noto Sans CJK SC", "DejaVu Sans", sans-serif')

#: studio 用 `'JetBrains Mono', monospace`。本机没装 JetBrains Mono，
#: 退到 DejaVu Sans Mono / Noto Sans Mono。
FONT_MONO = '"JetBrains Mono", "DejaVu Sans Mono", "Noto Sans Mono", monospace'


def sans(size: float, weight: int = 400) -> str:
    """QSS 用的 sans 字体声明，如 `font-family: ...; font-size: 12px; font-weight: 500`。

    ⚠ `size` 是**设计 px**，这里自动过 `px()` —— 调用点不要再乘 `SCALE`。
    """
    return f"font-family: {FONT_SANS}; font-size: {px(size)}px; font-weight: {weight};"


def mono(size: float, weight: int = 400) -> str:
    """QSS 用的等宽字体声明。studio 里数值/单位/端口固件串走等宽。"""
    return f"font-family: {FONT_MONO}; font-size: {px(size)}px; font-weight: {weight};"


# ────────────────────────── 圆角 ──────────────────────────
#: `--radius: 0.625rem` = 10.27px；其余是它的倍数（`index.css:39,194-200`）。
#: ⚠ 存的是**设计值**，用的时候一律走 `rad(key)`（它会乘 `SCALE`）。
RADIUS = {
    "sm": 6,        # 0.375rem × 16.44 = 6.16
    "md": 8,        # 0.5rem   × 16.44 = 8.22
    "lg": 10,       # 0.625rem × 16.44 = 10.27
    "xl": 14,       # 0.875rem × 16.44 = 14.38   ← 卡片
    "pill": 999,    # rounded-4xl / rounded-full
}


# ────────────────────────── 全局 QSS ──────────────────────────
def qss() -> str:
    """全局样式表。**只做"通用控件"**：

    卡片 / 徽标 / 分段控件 / 大 STOP 这些有自己语汇的，由 `cards.py` 各自
    `setStyleSheet` + `setProperty("role", ...)` 负责 —— 塞进全局表只会变成一大坨
    互相打架的选择器。
    """
    return f"""
/* ══════════ 基底 ══════════ */
QWidget {{
    {sans(12.5)}
    color: {C['ink']};
    background: transparent;
}}
QMainWindow, QWidget#Shell, QWidget#AppBg {{ background: {C['app_bg']}; }}

/* ══════════ 文本层级（照 --ink* 那一串）══════════ */
QLabel {{ background: transparent; }}
QLabel[role="cardTitle"] {{ {sans(15, 600)} color: {C['foreground']}; }}
QLabel[role="sectionTitle"] {{ {sans(14, 600)} color: {C['foreground']}; }}
QLabel[role="hint"] {{ {sans(12)} color: {C['ink_muted']}; }}
QLabel[role="hintSubtle"] {{ {sans(11.5)} color: {C['ink_subtle']}; }}
QLabel[role="fieldLabel"] {{ {sans(12.5)} color: {C['ink_muted']}; }}
QLabel[role="value"] {{ {mono(12.5, 700)} color: {C['ink']}; }}
QLabel[role="monoHint"] {{ {mono(11.5)} color: {C['ink_muted']}; }}
QLabel[role="danger"] {{ color: {C['danger']}; }}
QLabel[role="warn"] {{ color: {C['warn']}; }}
QLabel[role="ok"] {{ color: {C['ok']}; }}

/* ══════════ 输入类 ══════════
   ⚠ studio 的输入框高 32.88px（h-8）、圆角 8.22px（rounded-md）、描边 --input。
   Qt 的 QLineEdit 用 padding 撑高度（QSS 的 min-height 对部分控件不生效）。 */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    {sans(12.5)}
    color: {C['ink']};
    background: {C['card']};
    border: {px(1)}px solid {C['input']};
    border-radius: {rad('md')}px;
    padding: {px(4)}px {px(8)}px;
    min-height: {px(16)}px;
    selection-background-color: {C['info']};
    selection-color: #ffffff;
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border: {px(1)}px solid {C['ring']};
}}
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {{
    background: {C['line_soft']};
    color: {C['ink_ghost']};
}}
QLineEdit[readOnly="true"] {{ background: {C['line_soft']}; color: {C['ink_soft']}; }}
QLineEdit::placeholder {{ color: {C['ink_faint']}; }}

QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: {px(14)}px; border: none; background: transparent;
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: none; border-left: {px(3)}px solid transparent; border-right: {px(3)}px solid transparent;
    border-bottom: {px(4)}px solid {C['ink_faint']}; width: 0; height: 0;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: none; border-left: {px(3)}px solid transparent; border-right: {px(3)}px solid transparent;
    border-top: {px(4)}px solid {C['ink_faint']}; width: 0; height: 0;
}}

QComboBox::drop-down {{ border: none; width: {px(18)}px; }}
QComboBox::down-arrow {{
    image: none; border-left: {px(3)}px solid transparent; border-right: {px(3)}px solid transparent;
    border-top: {px(4)}px solid {C['ink_muted']}; width: 0; height: 0; margin-right: {px(6)}px;
}}
QComboBox QAbstractItemView {{
    background: {C['card']};
    border: {px(1)}px solid {C['line']};
    border-radius: {rad('md')}px;
    selection-background-color: {C['hover']};
    selection-color: {C['ink']};
    outline: none;
    padding: {px(4)}px;
}}

/* ══════════ 勾选 ══════════ */
QCheckBox {{ {sans(12.5)} color: {C['ink_strong']}; spacing: {px(7)}px; }}
QCheckBox::indicator {{
    width: {px(15)}px; height: {px(15)}px;
    border: {px(1)}px solid {C['line_strong']};
    border-radius: {rad('sm')}px;
    background: {C['card']};
}}
QCheckBox::indicator:hover {{ border-color: {C['ink_subtle']}; }}
QCheckBox::indicator:checked {{
    background: {C['chip']};
    border-color: {C['ink']};
    image: none;
}}
QCheckBox::indicator:checked:disabled {{ background: {C['ink_ghost']}; border-color: {C['ink_ghost']}; }}
QCheckBox:disabled {{ color: {C['ink_ghost']}; }}

/* ══════════ 按钮（照 studio button.tsx）══════════
   base：rounded-lg(10.27px) + 1px 透明描边 + 14.38px/500；active 下移 1px（QSS 做不到）。
   default 变体：底 --primary / 字 --primary-foreground。 */
QPushButton {{
    {sans(13)}
    color: {C['primary_foreground']};
    background: {C['primary']};
    border: {px(1)}px solid transparent;
    border-radius: {rad('lg')}px;
    padding: {px(5)}px {px(11)}px;
    min-height: {px(16)}px;
}}
QPushButton:hover {{ background: #2e2e2e; }}
QPushButton:pressed {{ background: #000000; }}
QPushButton:disabled {{ background: {C['muted']}; color: {C['ink_ghost']}; }}

/* outline 变体：亮色 --background 底 + --border 描边 */
QPushButton[variant="outline"] {{
    background: {C['background']};
    color: {C['foreground']};
    border: {px(1)}px solid {C['border']};
}}
QPushButton[variant="outline"]:hover {{ background: {C['muted']}; }}
QPushButton[variant="outline"]:disabled {{
    background: {C['background']}; color: {C['ink_ghost']}; border-color: {C['line']};
}}

/* secondary 变体 */
QPushButton[variant="secondary"] {{
    background: {C['secondary']}; color: {C['secondary_foreground']}; border-color: transparent;
}}
QPushButton[variant="secondary"]:hover {{ background: #ececec; }}
/* ⚠⚠ `:disabled` 一条都不能省。带属性选择器的 `[variant=...]` 规则**盖过**下面那条
   通用的 `QPushButton:disabled` ⇒ 少了它，"禁用"和"启用"会**渲染得一模一样**
   （离屏逐像素比对：0 个像素不同）—— 于是一个按不动的按钮看起来完全能按。
   2026-09-29 实测踩到：臂维护那四个 `secondary` 键在遥操运行时是禁用的，
   却和可点时长得一样。⭐ 判据 = `tests/test_gui_smoke.py::test_disabled_buttons_look_disabled`。 */
QPushButton[variant="secondary"]:disabled {{
    background: {C['line_soft']}; color: {C['ink_ghost']}; border-color: transparent;
}}

/* ghost 变体 */
QPushButton[variant="ghost"] {{
    background: transparent; color: {C['ink_strong']}; border-color: transparent;
}}
QPushButton[variant="ghost"]:hover {{ background: {C['muted']}; }}
QPushButton[variant="ghost"]:disabled {{
    background: transparent; color: {C['ink_ghost']};
}}

/* 行进/选中态（studio 用 --chip 深色胶囊表示「开」） */
QPushButton[variant="toggle"] {{
    background: {C['card']}; color: {C['ink_strong']};
    border: {px(1)}px solid {C['line_strong']};
    {sans(14, 600)}
    padding: {px(8)}px {px(16)}px;
    border-radius: {px(11)}px;
}}
QPushButton[variant="toggle"]:hover {{ background: {C['hover']}; }}
QPushButton[variant="toggle"]:checked {{
    background: {C['chip']}; color: {C['chip_fg']}; border-color: {C['ink']};
}}
QPushButton[variant="toggle"]:disabled {{
    background: {C['card']}; color: {C['ink_ghost']}; border-color: {C['line']};
}}

/* primary 大按钮（卡片右下那个「启动遥操」） */
QPushButton[variant="primaryAction"] {{
    {sans(14, 600)}
    background: {C['primary']}; color: {C['primary_foreground']};
    border: {px(1)}px solid transparent; border-radius: {px(11)}px;
    padding: {px(9)}px {px(16)}px;
}}
QPushButton[variant="primaryAction"]:hover {{ background: #2e2e2e; }}
QPushButton[variant="primaryAction"]:disabled {{ background: {C['muted']}; color: {C['ink_ghost']}; }}

/* ══════════ 表格 ══════════
   ⚠⚠ **这里绝不能写 `QTableWidget::item { ... }`。**
   一旦全局样式表里出现 `::item` 规则，Qt 就改用"样式表驱动"的单元格绘制，
   **item 自己的 `setBackground()` / `setForeground()` 会被整个忽略**。
   后果不是样式难看，是**安全指示消失**：关节表 `err` 列那套红/绿
   （`widgets.JointTable.update_from`，`err != 1` 才红）会变成一整列空白。
   ⚠ 而且**读到 model 的断言抓不到这个**（`item.background().color()` 照样是对的）
   ⇒ 判据必须落到**像素**上，见 `tests/test_gui_smoke.py::test_err_colour_reaches_the_pixels`。
   （2026-09-29 离屏 A/B 实测：带 `::item` 时整列不画；删掉即恢复。） */
QTableWidget, QTableView {{
    {sans(12)}
    background: {C['card']};
    alternate-background-color: {C['card']};
    border: none;
    gridline-color: {C['line_soft']};
    selection-background-color: {C['hover']};
    selection-color: {C['ink']};
    outline: none;
}}
QHeaderView::section {{
    {sans(11.5, 600)}
    color: {C['ink_muted']};
    background: {C['card']};
    border: none;
    border-bottom: {px(1)}px solid {C['line_soft']};
    padding: {px(4)}px {px(6)}px;
}}
QTableCornerButton::section {{ background: {C['card']}; border: none; }}

/* ══════════ 日志 / 滚动区 ══════════ */
QPlainTextEdit, QTextEdit {{
    {mono(11.5)}
    color: {C['ink_muted']};
    background: {C['card']};
    border: none;
    selection-background-color: {C['info_soft']};
}}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QAbstractScrollArea::corner {{ background: transparent; }}

QScrollBar:vertical {{ background: transparent; width: {px(9)}px; margin: 0; }}
QScrollBar::handle:vertical {{
    background: {C['line_strong']}; border-radius: {px(4)}px; min-height: {px(28)}px;
}}
QScrollBar::handle:vertical:hover {{ background: {C['ink_faint']}; }}
QScrollBar:horizontal {{ background: transparent; height: {px(9)}px; margin: 0; }}
QScrollBar::handle:horizontal {{
    background: {C['line_strong']}; border-radius: {px(4)}px; min-width: {px(28)}px;
}}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* ══════════ 分隔线 ══════════ */
QFrame[role="separator"] {{ background: {C['line_soft']}; border: none; max-height: {px(1)}px; }}

/* ══════════ 提示气泡 ══════════ */
QToolTip {{
    {sans(12)}
    color: {C['chip_fg']};
    background: {C['chip']};
    border: none;
    border-radius: {rad('md')}px;
    padding: {px(5)}px {px(8)}px;
}}
"""


#: 供测试/对账用的令牌原件（勿就地修改）。
TOKENS = dict(C)

#: 本应用用到的**全部按钮变体**（`None` = 不设 `variant` 属性的默认档）。
#: ⚠ 新增变体时**必须**加进来，并且要在 QSS 里给它配一条 `:disabled` ——
#: 见上面 secondary 那段的说明与 `test_disabled_buttons_look_disabled`。
BUTTON_VARIANTS = [None, "outline", "secondary", "ghost", "toggle", "primaryAction"]
