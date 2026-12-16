"""界面缩放（分辨率无关）的回归测试。

## 钉住的三条

1. **1920×1080 上必须与设计稿逐像素一致**（`SCALE == 1.0`）—— 否则所有调过的版式
   都得重调；这是本次改动的"零回归"判据。
2. **系数只跟屏幕高度**，上下限与 studio 的 `clamp(13px, 1.522vh, 36px)` 同口径
   （0.79 / 2.19）。RDK X5 那种小屏或 720p 面板上，界面按比例缩而不是溢出/被裁。
3. **窗口不许比屏幕大**：设计窗口 1560×980 在 1024×600 / 1280×720 上要贴边。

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
    def __init__(self, geo: _Geo):
        self._geo = geo

    def availableGeometry(self) -> _Geo:
        return self._geo


class _App:
    """最小化的 `QApplication` 桩 —— `init_scale()` 只碰 `primaryScreen()`。"""

    def __init__(self, w: int, h: int):
        self._screen = _Screen(_Geo(w, h))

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


def test_scale_ignores_unusable_heights():
    """拿不到屏幕高度（0 / None / NaN）时别乱缩 —— 保持 1.0。"""
    for bad in (0, -1, None, float("nan")):
        assert theme.scale_for(bad) == 1.0


def test_px_scales_and_never_collapses_to_zero(isolated):
    isolated.setattr(theme, "SCALE", 1.0)
    assert theme.px(12.5) == 12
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


def test_init_scale_honours_the_env_override(isolated):
    isolated.setenv(theme.SCALE_ENV, "1.5")
    assert theme.init_scale(_App(1920, 1080)) == pytest.approx(1.5), \
        "现场兜底：环境变量/--ui-scale 必须压过自动判定"


def test_override_still_records_the_screen(isolated):
    """⚠ 覆盖系数不等于忽略屏幕：`--ui-scale 1` 在小屏上也得把窗口夹住。"""
    isolated.setenv(theme.SCALE_ENV, "1")
    theme.init_scale(_App(1024, 600))
    assert theme.screen_size() == (1024, 600)
    assert theme.window_size(1560, 980) == (1024, 600), \
        "覆盖系数时窗口仍不许伸到屏幕外"


def test_init_scale_falls_back_on_bad_override(isolated):
    isolated.setenv(theme.SCALE_ENV, "不是数字")
    assert theme.init_scale(_App(1920, 1080)) == 1.0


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
