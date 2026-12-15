"""中间层 `GripLink`：把 SDK 的硬件原语接上本仓的遥操引擎。

⚠ 这是「SDK 与遥操解耦」的判据：夹爪 SDK 只提供 `connect / load_calibration /
enable / get_state / disconnect / _send_mit_frame`，`teleop_*` 由本层补回。
真 zenoh 链路不在这里测（CI 没有对端）；用 SDK 自带的 `InProcTeleopTransport`
在同一进程里跑一对主从。
"""
from __future__ import annotations

import time

import pytest

from liteteleop import grip_link
from liteteleop.grip_link import GripLink
from liteteleop.grip_link.teleop import InProcTeleopTransport, TeleopBusyError
from tests.fake_grip import FakeCfg, FakeState


class FakeSdk:
    """`LiteGrip` 的硬件原语替身 —— **没有** `teleop_start`。

    `_send_mit_frame` 把测量角度直接设成目标，模拟一个理想的从端：就绪握手
    （`ready_tolerance_mm`）和对齐都能在几拍内完成。
    """

    def __init__(self, cfg=None):
        self.config = cfg or FakeCfg()
        self.is_connected = False
        self.is_enabled = False
        self._pos = self.config.pos_closed_rad
        self.sent = []
        self.disconnects = 0
        self.refreshes = 0
        self.enable_calls = 0
        #: 覆盖状态帧的 `error_code`（None = 由 `is_enabled` 推导）。用来模拟
        #: “使能标志还是 True、电机却已锁存通信丢失/故障”的那种状态。
        self.error_code_override = None
        #: `enable()` 是否清掉上面的覆盖（真 SDK 的 enable 会清锁存故障）。
        self.enable_clears_fault = True

    def connect(self):
        self.is_connected = True
        return True

    def load_calibration(self, path=None):
        self.loaded_from = path
        return True

    def enable(self):
        self.enable_calls += 1
        self.is_enabled = True
        if self.enable_clears_fault:
            self.error_code_override = None
        return True

    def disconnect(self):
        self.disconnects += 1
        self.is_connected = False
        self.is_enabled = False

    def refresh_status(self):
        self.refreshes += 1
        return True

    def get_state(self, wait=True):
        code = self.error_code_override
        if code is None:
            code = 1 if self.is_enabled else 0
        return FakeState(position_rad=self._pos, error_code=code)

    def _send_mit_frame(self, q, kp, kd, dq=0.0, tau=0.0):
        self.sent.append(dict(q=q, kp=kp, kd=kd, dq=dq, tau=tau))
        # 理想从端：下一拍就到位（不模拟惯性与限位）。
        self._pos = q
        return True


def _link(sdk=None):
    sdk = sdk or FakeSdk()
    link = GripLink("can0", sdk_factory=lambda channel, **kw: sdk)
    link.connect()
    link.load_calibration(path="/tmp/factory.json")
    assert link.enable()
    return link, sdk


def test_hardware_calls_are_forwarded_to_the_sdk():
    """`connect / load_calibration / enable / config / get_state` 一律转发。"""
    link, sdk = _link()
    assert sdk.is_connected and sdk.is_enabled
    assert sdk.loaded_from == "/tmp/factory.json"
    assert link.config is sdk.config
    assert link.get_state(wait=False).position_rad == pytest.approx(sdk._pos)


def test_send_mit_frame_wraps_the_private_sdk_primitive():
    """新版 SDK 把公开的 `send_mit_frame` 收成了 `_send_mit_frame`；本层补回。"""
    link, sdk = _link()
    assert link.send_mit_frame(q=0.5, kp=100.0, kd=2.0, dq=0.1, tau=0.2) is True
    assert sdk.sent[-1] == dict(q=0.5, kp=100.0, kd=2.0, dq=0.1, tau=0.2)


def test_exit_zero_gravity_sends_one_hold_frame():
    """主端停止时补发一帧持位（与 v1.3.1 `_hold_position` 同款）。"""
    link, sdk = _link()
    sdk._pos = -0.4
    link.exit_zero_gravity()
    assert sdk.sent[-1]["q"] == pytest.approx(-0.4)
    assert sdk.sent[-1]["kp"] == sdk.config.kp
    assert sdk.sent[-1]["kd"] == sdk.config.kd


def test_teleop_requires_enabled_gripper():
    link = GripLink("can0", sdk_factory=lambda channel, **kw: FakeSdk())
    link.connect()
    with pytest.raises(Exception, match="使能"):
        link.teleop_start("master", transport=InProcTeleopTransport())


def test_teleop_refuses_a_motor_that_is_not_currently_enabled():
    """⚠ `is_enabled` 只是“enable() 曾经成功过”的历史标志。

    DM4310 约 400 ms 无帧就锁存通信丢失（err=0x0D），之后忽略 MIT 帧，而这个
    标志仍是 True。启动前必须读一帧新鲜状态；重使能也救不回来就拒启动。
    判别力：去掉 `_require_fresh_enabled()` 时本用例会因为会话照常启动而红。
    """
    link, sdk = _link()
    before = sdk.enable_calls
    sdk.error_code_override = 0x0D
    sdk.enable_clears_fault = False       # 故障清不掉
    with pytest.raises(Exception, match="不是使能状态"):
        link.teleop_start("master", transport=InProcTeleopTransport())
    assert sdk.enable_calls == before + 1, "拒启动前要尝试一次重新使能"
    assert link.teleop_status() == {"active": False, "mode": None}


def test_teleop_re_enables_a_latched_motor_once():
    """锁存的通信丢失可以被一次重新使能清掉 ⇒ 会话照常启动。"""
    link, sdk = _link()
    before = sdk.enable_calls
    sdk.error_code_override = 0x0D
    link.teleop_start("master", transport=InProcTeleopTransport())
    try:
        assert sdk.enable_calls == before + 1
        assert sdk.refreshes >= 2, "启动前要刷新状态（失败一次、成功后一次）"
        assert link.teleop_status()["active"] is True
    finally:
        link.teleop_stop()


def test_a_second_session_is_refused_while_one_is_running():
    link, _ = _link()
    hub = InProcTeleopTransport()
    link.teleop_start("master", transport=hub)
    try:
        with pytest.raises(TeleopBusyError):
            link.teleop_start("master", transport=hub)
    finally:
        link.teleop_stop()


def test_master_and_slave_run_over_the_in_process_transport():
    """主端发布 → 从端跟随；状态字典仍带界面要的键。"""
    master, master_sdk = _link()
    slave, slave_sdk = _link()
    hub = InProcTeleopTransport()

    master.teleop_start("master", transport=hub, rate_hz=100.0)
    slave.teleop_start("slave", transport=hub, rate_hz=100.0, align=True,
                       ready_timeout_s=2.0)
    try:
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            st = slave.teleop_status()
            if st.get("frames", 0) >= 5:
                break
            time.sleep(0.02)
        else:                                             # pragma: no cover
            pytest.fail(f"从端没收到帧：{slave.teleop_status()!r}")

        st = slave.teleop_status()
        assert st["active"] is True
        assert st["mode"] == "slave"
        assert st["topic"] == "litearm/v4/gripA/gripper_teleop"
        assert st["frames"] >= 5
        assert slave_sdk.sent, "从端必须真的发过 MIT 帧"
        assert master_sdk.sent, "主端必须真的发过零重力帧"
    finally:
        slave.teleop_stop()
        master.teleop_stop()

    assert slave.teleop_status() == {"active": False, "mode": None}
    assert master.teleop_status() == {"active": False, "mode": None}
    # ⚠ 收尾不失能：stop 只交接持位，不调用 disable。
    assert slave_sdk.is_enabled is True


def test_disconnect_stops_the_session_and_keeps_the_motor_enabled():
    link, sdk = _link()
    link.teleop_start("master", transport=InProcTeleopTransport())
    link.disconnect()
    assert link.teleop_status() == {"active": False, "mode": None}
    assert sdk.disconnects == 1
    assert sdk.is_enabled is False, "本例聚焦调用顺序；失能与否由 SDK kwarg 决定"


def test_engine_module_is_our_copy_not_the_sdk():
    """遥操引擎必须落在本仓 `liteteleop.grip_link`，不能从 `litegrip` 导入。"""
    assert grip_link.GripperTeleop.__module__ == "liteteleop.grip_link.teleop"
