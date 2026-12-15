"""`GripWorker` —— 构造护栏 / 前置 / 收尾 / **SDK 状态 → 界面快照** 的映射。

⚠⚠ 遥操本身（协议、环、watchdog、对齐、交接、非有限值拒收）在中间层
`liteteleop/grip_link/`，所以本文件**只**测 worker 这层包装：它把状态字典翻成
界面要的 `GripSnapshot`。遥操引擎的用例在 `tests/test_grip_link.py`；
`grip_link/teleop.py` 逐字取自 litegrip-python v1.3.1，语义不在这里重测。

⚠⚠ 夹爪硬件一律走 `FakeGrip` 替身。只有 SDK 落点/API 判据会 `import litegrip`；
它 vendored 在本仓（`litegrip/`），CI 不需要额外安装。
"""
import json
import sys
import time
import types
from pathlib import Path

import pytest

from liteteleop import grip_worker as gw
from liteteleop.grip_worker import (ROLE_MASTER, ROLE_SLAVE, GripNotReady,
                                    GripTeleopParams, GripWorker, check_ready,
                                    travel_mm_of)
from tests.fake_grip import NORMAL, REVERSE, FakeCfg, FakeGrip


# ════════════════════ 换算（本仓只留 travel_mm 一处）════════════════════

def test_travel_mm_matches_sdk_template():
    """正装模板 `1.605 rad × 74.8` ≈ 120.05 mm，与 `max_stroke_mm=120` 吻合。

    ⚠ 只留这一条换算：`openness↔rad` 的换算现在**只在 SDK 里**，本仓不该有副本。
    """
    assert travel_mm_of(FakeCfg(**NORMAL)) == pytest.approx(120.054, abs=0.01)


# ════════════════════ 构造期就拒退化参数（别留到线程里才崩）════════════════════

@pytest.mark.parametrize("kw,match", [
    (dict(rate_hz=0.0), "rate_hz"),
    (dict(rate_hz=-1.0), "rate_hz"),
    (dict(watchdog_ms=0.0), "watchdog_ms"),
    (dict(watchdog_ms=-5.0), "watchdog_ms"),
    (dict(poll_s=0.0), "poll_s"),
    (dict(poll_s=-1.0), "poll_s"),
])
def test_degenerate_construction_params_are_rejected(kw, match):
    """⚠ `rate_hz <= 0` / `watchdog_ms <= 0` 会被 SDK 的 `GripperTeleop` 拒掉；
    `watchdog_ms <= 0` 的语义是"从端**永远**判 stale ⇒ 一动不动"（能启动、但什么都
    不做的静默无用配置）。从线程里抛出来的表现只是"点了按钮没反应" ⇒ 构造时就拒。

    判别力：去掉 `__init__` 里那三条 `ValueError` 时本用例必红。

    ⚠ 力矩上限**不在这里** —— 它是遥操参数，校验在 `GripTeleopParams`（见下）。
    """
    with pytest.raises(ValueError, match=match):
        GripWorker("can0", **kw)


# ════════════════════ 遥操参数（点「启动夹爪遥操」那一刻才读）════════════════════

def test_zero_torque_limit_is_the_default_and_accepted():
    """默认 **0 = 关闭判定**（纯位置跟随）；0 是**合法**值，不是"没设"。

    判别力：把校验写成 `<= 0` 时本用例必红；把默认改回非零也会让这里的断言
    与 `test_teleop_start_receives_the_right_arguments` 一起红。
    """
    assert GripTeleopParams(ROLE_SLAVE).torque_limit_nm == 0.0
    assert GripTeleopParams(ROLE_SLAVE, torque_limit_nm=0.0).torque_limit_nm == 0.0


def test_negative_torque_limit_is_rejected():
    """只有负数要拒 —— 这条原本挂在 `GripWorker` 的构造上，现在跟着参数走。

    判别力：去掉 `GripTeleopParams.__post_init__` 里那条 `ValueError` 时本用例必红。
    """
    with pytest.raises(ValueError, match="torque_limit_nm"):
        GripTeleopParams(ROLE_SLAVE, torque_limit_nm=-0.1)


def test_bad_role_is_rejected():
    """⚠ 角色是**遥操参数** ⇒ 在参数上同步被拒。

    与臂同款：① 非法值要拒；② **不给**也要拒（不能默认成主端）—— `role` 没有
    默认值，所以"不给"由 dataclass 自己拒（`TypeError`），不用另写一条分支。
    判别力：把 `GripTeleopParams.__post_init__` 里那条校验删掉时本用例必红。
    """
    with pytest.raises(ValueError, match="role"):
        GripTeleopParams("bogus")
    with pytest.raises(TypeError):
        GripTeleopParams()                       # type: ignore[call-arg]


def test_set_teleop_without_params_is_rejected():
    """⚠ 启动必须给参数（**同步**抛，别让错误留到线程里变成"点了没反应"）。

    与臂同款 —— 不给就默认主端正是那种会造成事故的静默默认值。
    判别力：把 `set_teleop` 里那段校验删掉时本用例必红。
    """
    w = GripWorker("can0")
    with pytest.raises(ValueError, match="params"):
        w.set_teleop(True)


def test_topic_and_peer_host_come_from_the_params():
    """topic 由 `grip_id` 派生；空对端按回环算（与 `TeleopParams` 同款）。"""
    p = GripTeleopParams(ROLE_SLAVE, grip_id="gB", gpeer="")
    assert p.topic == "litearm/v4/gB/gripper_teleop"
    assert p.peer_host() == "127.0.0.1"
    assert GripTeleopParams(ROLE_SLAVE, gpeer="10.0.0.5").peer_host() == "10.0.0.5"


# ════════════════════ §8.1 前置：拒启动 ════════════════════

def test_check_ready_rejects_uncalibrated():
    with pytest.raises(GripNotReady, match="未标定"):
        check_ready(FakeCfg(calibrated=False))


def test_check_ready_rejects_zero_travel():
    with pytest.raises(GripNotReady, match="行程为零"):
        check_ready(FakeCfg(pos_closed_rad=0.5, pos_open_rad=0.5))


def test_check_ready_rejects_zero_rad_to_mm():
    with pytest.raises(GripNotReady, match="rad_to_mm"):
        check_ready(FakeCfg(rad_to_mm=0.0))


def test_worker_refuses_before_enabling():
    """⚠ 断言 `enable()` **一次都没被调用** —— 未标定的夹爪不该先上一次电再被拒。

    这正是本仓**留着** `check_ready` 的唯一理由：中间层的检查发生在
    `GripLink.teleop_start` 里，而那时调用方已经 `enable()` 过了。
    我们要的是**先拒、后使能**。
    """
    g = FakeGrip(calibrated=False)
    w = GripWorker("can0", gripper_factory=lambda _c: g)
    w.start()
    w.stop(timeout=5.0)
    assert g.enable_calls == 0, "拒绝启动必须发生在 enable() 之前"
    assert "未标定" in w.snapshot().error


# ════════════════════ §8 rule 6：收尾不失能 ════════════════════

def test_factory_keeps_motor_enabled_on_disconnect(monkeypatch):
    """⚠⚠ `_default_gripper_factory` 必须显式传 `disable_on_disconnect=False`。

    SDK `LiteGrip.__init__` 的默认值是 **True** —— 不传的话 `disconnect()`
    会把电机失能 ⇒ **掉力、松开**，让收尾那帧持位帧白做。
    **删掉这个 kwarg 时本用例必红。**

    ⚠ 断言打在**构造参数**上：行为在**构造时**就已决定。中间层
    `GripLink` 原样把 kwarg 交给 SDK。
    """
    seen = {}

    class _Recorder:
        def __init__(self, **kw):
            seen.update(kw)

    import liteteleop.grip_link as link
    monkeypatch.setattr(link, "GripLink", _Recorder)
    gw._default_gripper_factory("can0")
    assert seen.get("channel") == "can0"
    assert seen.get("disable_on_disconnect") is False


def test_worker_feeds_the_motor_watchdog_while_idle():
    """⚠ enable 之后、遥操未启动（以及 stop 之后）也必须持续发保活帧。

    DM4310 约 400 ms 无帧就锁存通信丢失并忽略 MIT 帧 ⇒ 旧实现在
    “连接 → 过几秒再点启动”的空窗里把夹爪放软了，而快照仍显示 connected。
    判别力：去掉 `_poll_loop` 里的 `_keepalive()` 时 `g.refreshes` 为 0。
    """
    g = FakeGrip()
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.3)
        assert g.refreshes >= 2, f"空闲期间必须保活，实际 {g.refreshes} 次"
        assert g.teleop_starts == [], "还没点启动，不该开会话"
    finally:
        w.stop(timeout=5.0)


def test_teleop_tuning_params_go_through_to_the_session():
    """对齐速度/领先量/ready 门/速度上限/触觉反馈必须原样进 `teleop_start`。

    这些都是旧实现写死成默认值的旋钮；不透传就等于界面改了也不生效。
    """
    g = FakeGrip()
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(
            ROLE_SLAVE, align_speed_mm_s=5.0, lead_cap_mm=1.0,
            require_ready=False, ready_timeout_s=0.0, dq_max=2.0,
            force_feedback=True))
        time.sleep(0.2)
        kw = g.teleop_starts[0]
        assert kw["align_speed_mm_s"] == pytest.approx(5.0)
        assert kw["lead_cap_mm"] == pytest.approx(1.0)
        assert kw["require_ready"] is False
        assert kw["ready_timeout_s"] == pytest.approx(0.0)
        assert kw["dq_max"] == pytest.approx(2.0)
        assert kw["force_feedback"] is True
    finally:
        w.stop(timeout=5.0)


@pytest.mark.parametrize("kw,match", [
    (dict(align_speed_mm_s=0.0), "align_speed_mm_s"),
    (dict(align_speed_mm_s=-5.0), "align_speed_mm_s"),
    (dict(lead_cap_mm=0.0), "lead_cap_mm"),
    (dict(ready_timeout_s=-1.0), "ready_timeout_s"),
    (dict(dq_max=0.0), "dq_max"),
])
def test_degenerate_teleop_params_are_rejected(kw, match):
    """退化的遥操参数在构造时就拒（别留到线程里变成“点了没反应”）。"""
    with pytest.raises(ValueError, match=match):
        GripTeleopParams(ROLE_SLAVE, **kw)


def test_teardown_stops_session_and_disconnects():
    """收尾顺序（spec §8 rule 5）：`teleop_stop()` **然后** `disconnect()`。

    `teleop_stop()` 让夹爪交接持位（主端退零重力 / 从端补一帧当前位），
    `disconnect()` 也**不失能**。⚠ `FakeGrip` **故意没有 `disable()`** ⇒
    任何"顺手失能"的路径会当场 `AttributeError`。
    """
    g = FakeGrip()
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g)
    w.start()
    time.sleep(0.15)
    w.set_teleop(True, GripTeleopParams(ROLE_MASTER))
    time.sleep(0.2)
    w.stop(timeout=5.0)
    assert g.teleop_stops >= 1, "收尾必须 teleop_stop（交接持位）"
    assert g.disconnects >= 1, "收尾必须 disconnect（否则进程可能挂死）"
    assert w.snapshot().connected is False
    assert w.snapshot().teleop_active is False


# ════════════════════ SDK：随包 vendored + 出厂标定 ════════════════════

def _fake_sdk(root: Path, *, primitives=True, factory=True):
    """造一个最小的 `litegrip` 模块（落在 root/litegrip），喂落点判据。"""
    pkg = root / "litegrip"
    pkg.mkdir(parents=True)
    init = pkg / "__init__.py"
    init.write_text("", encoding="utf-8")
    if factory:
        (pkg / "factory_calibration.json").write_text("{}", encoding="utf-8")

    mod = types.ModuleType("litegrip")
    mod.__file__ = str(init)

    class LiteGrip:
        pass

    if primitives:
        for name in gw._REQUIRED_SDK_API:
            setattr(LiteGrip, name, lambda self, *a, **k: None)
    mod.LiteGrip = LiteGrip
    return mod


def test_import_grip_sdk_accepts_the_vendored_copy():
    """随包的 `litegrip/` 就在仓库里 ⇒ 返回它的路径（启动日志打印它）。"""
    module = Path(gw.import_grip_sdk()).resolve()
    assert module.is_relative_to(gw.VENDORED_SDK_DIR)
    assert module.name == "__init__.py"


def test_import_grip_sdk_rejects_a_shadowing_package(monkeypatch, tmp_path):
    """同名包从 `sys.path` 抢先时**报错**，而不是静默用错实现。

    判别力：去掉落点核对时本用例会通过而红。
    """
    monkeypatch.setitem(sys.modules, "litegrip", _fake_sdk(tmp_path))
    with pytest.raises(gw.GripSdkUnavailable, match="不是随包"):
        gw.import_grip_sdk()


def test_import_grip_sdk_rejects_an_incomplete_vendored_copy(
        monkeypatch, tmp_path):
    """落点对，但缺中间层依赖的硬件原语 ⇒ 不是本仓用的那份 SDK。"""
    monkeypatch.setattr(gw, "VENDORED_SDK_DIR", tmp_path.resolve())
    monkeypatch.setitem(sys.modules, "litegrip",
                        _fake_sdk(tmp_path, primitives=False))
    with pytest.raises(gw.GripSdkUnavailable, match="硬件原语"):
        gw.import_grip_sdk()


def test_import_grip_sdk_rejects_a_vendored_copy_without_calibration(
        monkeypatch, tmp_path):
    """落点对、API 在，但缺 `factory_calibration.json` ⇒ 安装包不完整。"""
    monkeypatch.setattr(gw, "VENDORED_SDK_DIR", tmp_path.resolve())
    monkeypatch.setitem(sys.modules, "litegrip",
                        _fake_sdk(tmp_path, factory=False))
    with pytest.raises(gw.GripSdkUnavailable, match="factory_calibration"):
        gw.import_grip_sdk()


def test_import_grip_sdk_reports_a_missing_package(monkeypatch):
    """随包副本缺失时给出可执行的修法，而不是把 `ModuleNotFoundError` 甩给用户。"""
    monkeypatch.setitem(sys.modules, "litegrip", None)
    with pytest.raises(gw.GripSdkUnavailable, match="重新安装本包"):
        gw.import_grip_sdk()


def test_factory_calibration_path_is_the_vendored_factory_file():
    """出厂标定 = 随包 SDK 目录里的 `factory_calibration.json`，且已标定。"""
    path = Path(gw.factory_calibration_path()).resolve()
    assert path == (gw.VENDORED_SDK_DIR / "factory_calibration.json").resolve()
    assert json.loads(path.read_text(encoding="utf-8"))["calibrated"] is True


def test_worker_loads_the_selected_production_calibration(monkeypatch):
    """⚠⚠ 生产路径必须按 `calibration_path_for()` 选标定，并把实际路径记进快照。

    判别力：把 `_run` 里的 `load_calibration(path=...)` 改回无参调用时，
    `FakeGrip.loaded_path` 会是 `None`；把 `_resolve_calibration_path` 改回
    永远取出厂文件时，本用例拿到的是别的路径 —— 两种都会红。
    """
    g = FakeGrip()
    monkeypatch.setattr(gw, "_default_gripper_factory", lambda _c: g)
    monkeypatch.setattr(gw, "calibration_path_for",
                        lambda channel: "/tmp/site/can1_calibration.json")
    w = GripWorker("can1", poll_s=0.02)
    try:
        w.start()
        time.sleep(0.2)
        assert g.loaded_path == "/tmp/site/can1_calibration.json"
        assert g.loaded is True
        assert w.snapshot().calibration == "/tmp/site/can1_calibration.json"
    finally:
        w.stop(timeout=5.0)


def test_calibration_path_prefers_the_environment_override(tmp_path, monkeypatch):
    """`$LITEGRIP_CALIB` 是显式选择，优先级最高。"""
    monkeypatch.setenv("LITEGRIP_CALIB", "/tmp/env_calibration.json")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert gw.calibration_path_for("can0") == "/tmp/env_calibration.json"


def test_calibration_path_prefers_the_site_file(tmp_path, monkeypatch):
    """有现场标定（`~/.litegrip/<channel>_calibration.json`）就不再用出厂文件。

    ⚠ 现场标定才带着这台夹爪的限位与 mm/rad；出厂文件是参考机的几何。
    """
    monkeypatch.delenv("LITEGRIP_CALIB", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    site = tmp_path / ".litegrip" / "can0_calibration.json"
    site.parent.mkdir()
    site.write_text("{}", encoding="utf-8")
    assert Path(gw.calibration_path_for("can0")) == site


def test_calibration_path_falls_back_to_the_factory(tmp_path, monkeypatch):
    """没有现场标定、也没给环境变量时才退回随包出厂文件。"""
    monkeypatch.delenv("LITEGRIP_CALIB", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(gw, "factory_calibration_path",
                        lambda: "/sdk/factory_calibration.json")
    assert gw.calibration_path_for("can1") == "/sdk/factory_calibration.json"


def test_injected_calibration_path_is_passed_through():
    """注入替身时可用 `calibration_path=` 断言加载的是哪一份。"""
    g = FakeGrip()
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g,
                   calibration_path="/tmp/test_calibration.json")
    try:
        w.start()
        time.sleep(0.2)
        assert g.loaded_path == "/tmp/test_calibration.json"
    finally:
        w.stop(timeout=5.0)


# ════════════════════ §8 rule 10：失败必须可见（不能静默死掉）════════════════════

def test_enable_failure_is_not_silent():
    """⚠⚠ `enable()` 失败**必须**报出来。

    真 SDK **不抛** —— 只返回一个 falsy 的 `EnableResult`，此后 `send_mit_frame`
    恒返回 `False`。不查的实测后果：`error=''`、`connected=True`、
    `frames_sent` 一直涨，而**电机根本没使能（夹爪是软的）**。

    判别力：去掉 `_run` 里那句 `if not self._grip.enable(): raise` 时本用例必红。
    """
    g = FakeGrip(enable_ok=False)
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.25)
        snap = w.snapshot()
        assert "使能失败" in snap.error, f"enable 失败必须记进 error，实际 {snap.error!r}"
        assert g.enable_calls == 1
        assert g.teleop_starts == [], "使能失败就不该去 teleop_start"
    finally:
        w.stop(timeout=5.0)


def test_teleop_start_failure_is_recorded():
    """`teleop_start` 抛（`TeleopNotReady` / `TeleopBusyError` / …）⇒ 记 error。

    `error` 也是**错误恢复**的触发条件（`main_window._on_grip_state` 靠它丢掉
    worker 让用户能重试）⇒ 不能吞。
    """
    g = FakeGrip()
    g.raise_on_teleop_start = RuntimeError("teleop is already running")
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(ROLE_MASTER))
        time.sleep(0.25)
        assert "already running" in w.snapshot().error, \
            f"teleop_start 的异常必须被记下来，实际 {w.snapshot().error!r}"
    finally:
        w.stop(timeout=5.0)


# ════════════════════ SDK 状态 → GripSnapshot 的映射 ════════════════════

def test_master_status_maps_frames_to_sent_and_matching():
    """主端：`frames` → `frames_sent`（不是 received），`matching` 透传。"""
    g = FakeGrip()
    g.teleop_status_extra = {"openness": 0.4, "position_mm": 42.0, "force_n": 3.5,
                             "matching": True, "loop_hz": 48.0}
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(ROLE_MASTER))
        time.sleep(0.25)
        s = w.snapshot()
        assert s.teleop_active is True
        assert s.frames_sent > 0, "主端要把 frames 记成 sent"
        assert s.frames_received == 0
        assert s.matching is True
        assert s.openness == pytest.approx(0.4)
        assert s.position_mm == pytest.approx(42.0)
        assert s.force_n == pytest.approx(3.5)
        assert s.loop_hz == pytest.approx(48.0)
    finally:
        w.stop(timeout=5.0)


def test_slave_status_maps_frames_to_received_and_watchdog():
    """从端：`frames` → `frames_received`；`stale` 的**假→真跳变**要计一次
    `watchdog_trips`（不是每拍都加）；`frame_age` 由 `last_frame_age_ms` 换算。
    """
    g = FakeGrip()
    g.teleop_status_extra = {"openness": 0.6, "position_mm": 60.0, "force_n": 1.0,
                             "stale": True, "fault": "fault 11: MOS 过温",
                             "rejected": 3, "send_failed": 2,
                             "last_frame_age_ms": 250.0}
    w = GripWorker("can1", poll_s=0.02,
                   gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(ROLE_SLAVE))
        time.sleep(0.35)
        s = w.snapshot()
        assert s.frames_received > 0, "从端要把 frames 记成 received"
        assert s.frames_sent == 0
        assert s.stale is True
        assert s.watchdog_trips == 1, "stale 一直为真也只算一次跳变"
        assert s.frame_age == pytest.approx(0.25)
        assert s.rejected == 3
        assert s.send_failed == 2
        assert "过温" in s.fault
        assert s.matching is False, "matching 是主端字段"
    finally:
        w.stop(timeout=5.0)


def test_slave_mismatch_warning_from_status():
    """§7.3：从端从 `position_mm / openness` 反推主端 travel ≈ 60 mm，
    与本端 120 mm 差太多 ⇒ 告警一次（挡"主从装了不同型号夹爪"）。
    """
    g = FakeGrip()
    g.teleop_status_extra = {"openness": 0.5, "position_mm": 30.0}
    w = GripWorker("can1", poll_s=0.02,
                   gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(ROLE_SLAVE))
        time.sleep(0.25)
        assert "不一致" in w.snapshot().mismatch
    finally:
        w.stop(timeout=5.0)


def test_status_without_session_does_not_zero_the_readout():
    """⚠ 会话没起来时 `teleop_status()` 只有 `{"active": False, "mode": None}`
    （**没有 `topic`**）—— 那不是一份状态，别拿它把上一帧的读数清成 0。

    判别力：把 `_update` 里的 `has_session` 判据去掉（无条件覆盖）时，
    本用例会因为读数被清零而红。
    """
    g = FakeGrip()
    g.teleop_status_extra = {"openness": 0.7, "position_mm": 70.0}
    w = GripWorker("can1", poll_s=0.02,
                   gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(ROLE_SLAVE))
        time.sleep(0.25)
        assert w.snapshot().openness == pytest.approx(0.7)
        w.set_teleop(False)                       # 停会话 ⇒ 状态回落到无会话形态
        time.sleep(0.25)
        assert w.snapshot().openness == pytest.approx(0.7), \
            "无会话的状态不是一份读数，不该把上一帧清成 0"
    finally:
        w.stop(timeout=5.0)


# ════════════════════ 会话自行结束时**不重启风暴** ════════════════════

def test_self_ended_session_does_not_restart_storm():
    """⚠⚠ SDK 的会话自己结束（CAN 出错 / 环退出）时 `_want` 还是 True。

    若判序是"想启动 且 没在跑 ⇒ 启动"，就**每一拍都重启一次**（重启风暴）。
    本仓明确收手：清 `_want`、让界面弹回「启动」，由用户决定要不要再来一次。

    判别力：把 `_poll_loop` 里"会话自行结束"那条移到 `_want and not running`
    **之后**（即原顺序）时，本用例会因为 `teleop_starts` 一路涨而红。
    """
    g = FakeGrip()
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(ROLE_MASTER))
        time.sleep(0.2)
        assert len(g.teleop_starts) == 1
        g.teleop_running = False                  # 会话"自己"结束
        time.sleep(0.3)
        assert len(g.teleop_starts) == 1, "会话自行结束不许被反复重启"
        assert w._want is False, "要收手（清 _want），否则下一拍又重启"
        assert w.snapshot().teleop_active is False
    finally:
        w.stop(timeout=5.0)


# ════════════════════ 传给 SDK 的实参 ════════════════════

@pytest.mark.parametrize("role,gcan,gpeer", [
    (ROLE_MASTER, "can0", "127.0.0.1"),
    (ROLE_SLAVE, "can1", "10.0.0.5"),
])
def test_teleop_start_receives_the_right_arguments(role, gcan, gpeer):
    """⚠ 模式、`link`、`host`、端口、`grip_id`、`watchdog_s`、`rate_hz` 都要对。

    `host` 的规矩：**主端只监听 ⇒ 传 None**；从端必须传对端地址。
    `watchdog_s` 是**秒**，本仓的 `watchdog_ms` 要除以 1000（传错就是量纲 bug）。
    """
    g = FakeGrip()
    w = GripWorker(gcan, rate_hz=100.0, watchdog_ms=250.0,
                   poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(
            role, grip_id="gB", gpeer=gpeer, gport=17449, align=False))
        time.sleep(0.2)
        assert g.teleop_starts, "应当已经 teleop_start"
        kw = g.teleop_starts[0]
        assert kw["mode"] == role
        assert kw["link"] == "zenoh"
        assert kw["host"] == (None if role == ROLE_MASTER else gpeer)
        assert kw["port"] == 17449
        assert kw["grip_id"] == "gB"
        assert kw["align"] is False
        assert kw["watchdog_s"] == pytest.approx(0.25)
        assert kw["rate_hz"] == pytest.approx(100.0)
        assert kw["torque_limit_nm"] == pytest.approx(0.0), \
            "默认 0 = 关闭判定；参数值要透传下去"
        # 过力矩改为**限力保持**（夹住不掉），不再是卸力弹开。
        assert kw["torque_guard_action"] == "hold"
    finally:
        w.stop(timeout=5.0)


def test_torque_limit_is_passed_through_to_the_sdk():
    """本仓的 `torque_limit_nm` 必须原样进 `teleop_start` —— 它就靠这个生效。

    判别力：把 `_start_session` 里的 `torque_limit_nm=` 删掉时本用例必红
    （那样 SDK 会用**它自己的**默认值，界面上设的 2.5 就白设了）。
    """
    g = FakeGrip()
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(ROLE_SLAVE, torque_limit_nm=2.5))
        time.sleep(0.2)
        assert g.teleop_starts[0]["torque_limit_nm"] == pytest.approx(2.5)
    finally:
        w.stop(timeout=5.0)


def test_a_changed_port_applies_on_the_next_start():
    """⚠⚠ 回归 issue #12：worker 建好之后改端口，**下一次启动就要用新端口**。

    旧设计把端口定死在构造里、而 worker 一直复用 ⇒ 改过的值静默失效，日志还报旧值。
    后果不是"链路变差"而是"没有链路"：zenoh 严格点对点 ⇒ 端口不一致一帧都收不到
    （从端只有「对齐超时」，主端只说「已发 N 帧」，没有一处指向端口）。

    判别力：把 `_start_session` 改回读一个构造时存下的端口时本用例必红。
    """
    g = FakeGrip()
    w = GripWorker("can1", poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(ROLE_SLAVE, gport=17448))
        time.sleep(0.2)
        assert g.teleop_starts[0]["port"] == 17448

        w.set_teleop(False)                       # 停会话 …
        time.sleep(0.2)
        w.set_teleop(True, GripTeleopParams(ROLE_SLAVE, gport=17465))
        time.sleep(0.2)                           # … 改了端口再启动
        assert g.teleop_starts[-1]["port"] == 17465, \
            "改过的端口必须在下一次启动生效（issue #12）"
    finally:
        w.stop(timeout=5.0)


def test_slave_status_maps_the_torque_guard():
    """从端的力矩保护状态要进快照 —— 否则"限力保持"与"正常持位"在界面上一样。

    ⚠ `torque_nm` 是**从端自己**的力矩读数，不是帧里的 `force_n`（那是主端的）。
    """
    g = FakeGrip()
    g.teleop_status_extra = {"torque_nm": 1.42, "over_torque": True,
                             "torque_trips": 2}
    w = GripWorker("can1", poll_s=0.02,
                   gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.15)
        w.set_teleop(True, GripTeleopParams(ROLE_SLAVE))
        time.sleep(0.25)
        s = w.snapshot()
        assert s.torque_nm == pytest.approx(1.42)
        assert s.over_torque is True
        assert s.torque_trips == 2
    finally:
        w.stop(timeout=5.0)


# ════════════════════ 收尾超时：不许清掉线程引用 ════════════════════

def test_stop_timeout_keeps_the_thread_reference():
    """⚠ 收尾超时时**不能**清掉 `self._thread`。

    清了就没人知道那条线程还活着 ⇒ 调用方会再建一个 worker，
    两条线程同时抢**同一个 CAN** 与**同一个 zenoh 端口**。
    保留引用 ⇒ 再点一次「停止」能重试 join，`is_alive()` 也能被问到。

    判别力：把 `stop()` 里那句超时 `return` 去掉（即无论超时都清 `_thread`）时必红。
    """
    class _SlowDisconnect(FakeGrip):
        def disconnect(self):
            time.sleep(1.5)
            super().disconnect()

    g = _SlowDisconnect()
    w = GripWorker("can0", poll_s=0.02, gripper_factory=lambda _c: g)
    try:
        w.start()
        time.sleep(0.2)
        w.stop(timeout=0.2)                   # 故意短于 disconnect 的 1.5 s
        assert w.is_alive() is True, "超时后线程仍在跑，必须能被问到"
        assert w._thread is not None, "超时时不许清掉线程引用"
        w.stop(timeout=5.0)                   # 再点一次能重试收尾
        assert w.is_alive() is False
    finally:
        w.stop(timeout=5.0)
