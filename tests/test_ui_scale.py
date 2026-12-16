"""界面缩放（分辨率无关）的回归测试。

## 钉住的几条

1. **1920×1080 面板上必须与设计稿逐像素一致**（`SCALE == 1.0`）—— 否则所有调过的
   版式都得重调；这是本次改动的"零回归"判据。任务栏/面板不参与：系数按**全屏**
   高度算，只有窗口的夹边用可用区域。
2. **系数只跟屏幕高度**，上下限与 studio 的 `clamp(13px, 1.522vh, 36px)` 同口径
   （0.79 / 2.19），并且换算到**设备像素**口径 —— 1080p 桌面开 200% 时系数是 0.5
   （字还是 12 设备 px），不是被地板抬到 0.79。
3. **窗口不许比屏幕大**：设计窗口 1560×980 在 1024×600 / 1280×720 上要贴边。
4. **`--ui-scale` 是设备口径**：1.0 就是设计尺寸，与桌面自己的缩放无关。

⚠ 全局系数是模块级状态：每条用例都用 `monkeypatch` 记账，结束时自动还原，
别让一处 2.0 漏到别的用例里。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest                                                    # noqa: E402

pytest.importorskip("PyQt5")

from PyQt5 import QtWidgets                                      # noqa: E402

from liteteleop.gui import theme                                 # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app


@pytest.fixture
def isolated(monkeypatch):
    """把缩放相关的模块状态与分支环境变量隔离掉，用例之间互不影响。"""
    monkeypatch.setattr(theme, "SCALE", 1.0)
    monkeypatch.setattr(theme, "_SCREEN_SIZE", (3840, 2160))
    monkeypatch.delenv(theme.SCALE_ENV, raising=False)
    return monkeypatch


# ────────────────────────── 纯函数 ──────────────────────────

class _Geo:
    def __init__(self, w: int, h: int):
        self._w, self._h = w, h

    def width(self) -> int:
        return self._w

    def height(self) -> int:
        return self._h


class _Screen:
    """`QScreen` 的最小桩：几何、可用区域、设备像素比。

    ⚠ 与 Qt 一致：`geometry()` / `availableGeometry()` 都是**逻辑 px**（已经被
    dpr 除过），所以 4K@200% 报的是 1920×1080 逻辑。
    """

    def __init__(self, w: int, h: int, avail: tuple, dpr: float):
        self._g = _Geo(w, h)
        self._a = _Geo(*avail)
        self._dpr = dpr

    def geometry(self) -> _Geo:
        return self._g

    def availableGeometry(self) -> _Geo:
        return self._a

    def devicePixelRatio(self) -> float:
        return self._dpr


class _App:
    def __init__(self, w: int, h: int, *, avail=None, dpr: float = 1.0):
        self._screen = _Screen(w, h, avail or (w, h), dpr)

    def primaryScreen(self):
        return self._screen


def test_design_height_is_scale_one():
    """⚠ 1080 高 ⇒ 1.0。改这个数等于重调整份设计稿。"""
    assert theme.scale_for(1080) == 1.0


def test_scale_follows_screen_height():
    assert theme.scale_for(2160) == pytest.approx(2.0)
    assert theme.scale_for(1440) == pytest.approx(1440 / 1080)


def test_scale_is_clamped_like_studio():
    """上下限取自 studio 的 `clamp(13px, 1.522vh, 36px)`。"""
    assert theme.scale_for(600) == pytest.approx(theme.SCALE_MIN)
    assert theme.scale_for(720) == pytest.approx(theme.SCALE_MIN)
    assert theme.scale_for(4320) == pytest.approx(theme.SCALE_MAX)


def test_scale_is_measured_in_device_pixels():
    """⚠ 上下限按**设备像素**口径夹：1080p 开 200%（逻辑 540）仍是 1.0。

    判别力：不乘 dpr 时这里是 0.79 —— 界面比设计大 58%，而 `--ui-scale 1`
    又会变成 2 倍设计，两种都错。
    """
    assert theme.scale_for(540, 2.0) == pytest.approx(1.0)
    assert theme.scale_for(240, 2.0) == pytest.approx(theme.SCALE_MIN), \
        "480 设备 px 高的桌面远小于基准 ⇒ 落到 0.79 的地板"


def test_scale_ignores_unusable_inputs():
    """拿不到屏幕/DPI（0 / None / NaN）时别乱缩 —— 保持 1.0。"""
    for bad in (0, -1, None, float("nan")):
        assert theme.scale_for(bad) == 1.0
        assert theme.scale_for(1080, bad) == 1.0


def test_px_scales_and_keeps_zero_meaningful(isolated):
    isolated.setattr(theme, "SCALE", 1.0)
    assert theme.px(12.5) == 12
    assert theme.px(0) == 0, "0 是「不要这个尺寸」，不该被抬成 1"
    isolated.setattr(theme, "SCALE", 2.0)
    assert theme.px(12.5) == 25
    isolated.setattr(theme, "SCALE", 0.79)
    assert theme.px(1) == 1, "1px 的描边在缩小档上也不许变成 0"


def test_window_is_clamped_to_the_screen(isolated):
    isolated.setattr(theme, "_SCREEN_SIZE", (1280, 720))
    isolated.setattr(theme, "SCALE", 1.0)
    assert theme.window_size(1560, 980) == (1280, 720), \
        "1560×980 在 1280×720 的屏幕上必须贴边，不能伸到屏幕外"
    isolated.setattr(theme, "SCALE", theme.SCALE_MIN)
    assert theme.window_size(1560, 980) == (1232, 720)


# ────────────────────────── 启动时定系数 ──────────────────────────

def test_init_scale_uses_the_screen_height(isolated):
    assert theme.init_scale(_App(1280, 720)) == pytest.approx(theme.SCALE_MIN)
    assert theme.screen_size() == (1280, 720)


def test_1080p_at_200_percent_is_half_a_logical_scale(isolated):
    """1080p + GNOME 200%：逻辑 960×540、dpr 2 ⇒ 逻辑系数 0.5、窗口折半。

    设备口径仍是 1.0：12 设计 px → 6 逻辑 px → 12 设备 px，与设计一致。
    """
    assert theme.init_scale(_App(960, 540, avail=(960, 540), dpr=2.0)) == pytest.approx(0.5)
    assert theme.window_size(1560, 980) == (780, 490)


def test_4k_at_200_percent_keeps_the_design_scale(isolated):
    """4K + 200%：逻辑 1920×1080、dpr 2 ⇒ 逻辑系数 1.0（设备口径 2.0）。"""
    assert theme.init_scale(_App(1920, 1080, avail=(1920, 1080), dpr=2.0)) == pytest.approx(1.0)


def test_taskbar_does_not_shrink_the_design(isolated):
    """⚠ 系数按**全屏**高度算：1080p 上一个 27px 的顶栏不该把它拉到 0.975。

    只有窗口的夹边用可用区域（它确实不能压到任务栏底下）。
    """
    theme.init_scale(_App(1920, 1080, avail=(1920, 1053)))
    assert theme.SCALE == pytest.approx(1.0)
    assert theme.screen_size() == (1920, 1053), "夹边仍要用可用区域"


def test_init_scale_honours_the_env_override(isolated):
    isolated.setenv(theme.SCALE_ENV, "1.5")
    assert theme.init_scale(_App(1920, 1080)) == pytest.approx(1.5), \
        "现场兜底：环境变量/--ui-scale 必须压过自动判定"


def test_override_means_design_size_regardless_of_desktop_scale(isolated):
    """⚠ `--ui-scale 1` = 设计尺寸：200% 桌面上要折成逻辑 0.5，不是 1.0。

    判别力：覆盖值不除以 dpr 时，200% 桌面上运行 `--ui-scale 1` 会让界面**变成
    设计的 2 倍** —— 比不设还糟。
    """
    isolated.setenv(theme.SCALE_ENV, "1")
    assert theme.init_scale(_App(960, 540, avail=(960, 540), dpr=2.0)) == pytest.approx(0.5)


def test_init_scale_falls_back_on_bad_override(isolated):
    for bad in ("不是数字", "nan", "inf"):
        isolated.setenv(theme.SCALE_ENV, bad)
        assert theme.init_scale(_App(1920, 1080)) == 1.0, bad


def test_override_still_records_the_screen(isolated):
    """⚠ 覆盖系数不等于忽略屏幕：`--ui-scale 1` 在小屏上也得把窗口夹住。"""
    isolated.setenv(theme.SCALE_ENV, "1")
    theme.init_scale(_App(1024, 600))
    assert theme.screen_size() == (1024, 600)
    assert theme.window_size(1560, 980) == (1024, 600), \
        "覆盖系数时窗口仍不许伸到屏幕外"


# ────────────────────────── 样式与控件真的跟着走 ──────────────────────────

def test_qss_is_pixel_identical_at_the_design_height(qapp, isolated):
    """1080 上：字号/内边距与设计稿一致（零回归判据）。"""
    isolated.setattr(theme, "SCALE", 1.0)
    css = theme.qss()
    assert "font-size: 12px" in css, "12.5px 的身体字号（四舍五入）不见了"
    assert f"padding: {theme.px(4)}px {theme.px(8)}px" in css


def test_qss_scales_more_than_fonts(qapp, isolated):
    """⚠ 只缩字号是不够的：内边距/勾选框/箭头也得缩，否则字大了框没大。

    判别力：把 `qss()` 里的某个 px 字面量漏掉 `px()` 时，这条会在 2.0 档下红。
    """
    isolated.setattr(theme, "SCALE", 2.0)
    css = theme.qss()
    assert "padding: 8px 16px" in css, "输入框内边距没跟着缩"
    assert "width: 30px; height: 30px" in css, "勾选框没跟着缩"


def test_widgets_use_the_scaled_tokens(qapp, isolated):
    """控件层同样过 `px()`：固定高度/固定宽度都按系数走。"""
    from liteteleop.gui.cards import StatusPill, Card

    isolated.setattr(theme, "SCALE", 2.0)
    pill = StatusPill("未连接")
    assert pill.height() == theme.px(27) == 54, \
        f"状态胶囊没按系数定高，实际 {pill.height()}"
    card = Card("t")
    assert card.layout().contentsMargins().left() == theme.px(12) == 24


def test_main_window_is_clamped_and_maximizes_when_it_does_not_fit(qapp, isolated):
    """⚠ 窗口真的会按夹过的尺寸开，并且顶到屏幕边时走最大化的判据。

    判别力：把 `resize(*theme.window_size(...))` 改回 `resize(1560, 980)` 时，
    1024×600 的桩屏幕上第一条断言会红。
    """
    from liteteleop.gui.main_window import MainWindow, _fills_screen
    from liteteleop.settings import Settings

    isolated.setattr(theme, "_SCREEN_SIZE", (1024, 600))
    isolated.setattr(theme, "SCALE", theme.SCALE_MIN)
    w = MainWindow(Settings())
    try:
        assert w.width() <= 1024 and w.height() <= 600, \
            f"窗口 {w.width()}×{w.height()} 伸出了 1024×600 的屏幕"
        assert _fills_screen(w), "贴边的窗口应当走 showMaximized() 那条路"
    finally:
        w.close()

    probe = QtWidgets.QWidget()
    probe.resize(800, 500)
    assert not _fills_screen(probe), "装得下就不该最大化（用户自己拉的窗口别抢）"
    probe.close()
