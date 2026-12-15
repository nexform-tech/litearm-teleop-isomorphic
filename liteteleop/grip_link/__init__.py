"""遥操 ↔ 夹爪 SDK 的中间层。

## 为什么有这一层

夹爪 SDK（`litegrip/`）和遥操是两个仓库、两条演进线。SDK 的
`test/device-validation-20261125` 分支把遥操整块拿掉了（`4a28a4f` 删除
`teleop.py` / `zenoh_link.py` / `trajectory.py`），只保留「连上、标定、使能、
读状态、发一帧 MIT」这些硬件原语；而本仓的 `GripWorker` 需要的
`teleop_start/teleop_stop/teleop_status` 只有旧版 SDK 才有。

与其把遥操再塞回 SDK（那是在维护一个 fork），不如把**遥操引擎**搬进本仓的
这一层：它只依赖 SDK 暴露的硬件原语，SDK 可以整目录替换、不必改一个字节。
两边因此解耦：

- SDK 负责 CAN / 电机 / 标定 / 单帧跟随原语；
- 本层负责主从环、zenoh 点对点链路、就绪握手、watchdog、对齐斜坡、力矩保护；
- `GripWorker` 只跟本层打交道，接口仍是 `connect / load_calibration / enable /
  teleop_start / teleop_status / teleop_stop / disconnect`。

## 来源

`teleop.py` 与 `zenoh_link.py` 逐字取自 litegrip-python v1.3.1（commit
`b1d2cfe`）的 `src/litegrip/`，只改了一处 import：
`from .exceptions import LiteGripError` → `from litegrip.exceptions import
LiteGripError`。它们不随 SDK 的版本走；本仓自己测试、自己演进。

`GripLink` 是适配器：把 SDK 的 `LiteGrip` 包成遥操引擎要的「gripper」对象
（补上新版 SDK 已经收成内部的 `send_mit_frame` / `exit_zero_gravity`），
并补回 `teleop_*` 三个方法。

## 不要做的事

不要在这里碰 CAN 帧格式、标定换算或电机协议 —— 那些属于 SDK。本层只做
「读一帧、算目标、发一帧」和链路/会话管理。
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Optional

from litegrip.exceptions import NotInitializedError

from .teleop import (
    DEFAULT_ALIGN_SPEED_MM_S,
    DEFAULT_DQ_MAX,
    DEFAULT_FEEDBACK_DAMPING,
    DEFAULT_FEEDBACK_GAIN_NM_PER_N,
    DEFAULT_FEEDBACK_MAX_TAU_NM,
    DEFAULT_FEEDBACK_THRESHOLD_N,
    DEFAULT_FEEDBACK_TIMEOUT_S,
    DEFAULT_GRIP_ID,
    DEFAULT_GRIP_PORT,
    DEFAULT_LEAD_CAP_MM,
    DEFAULT_READY_PERIOD_S,
    DEFAULT_READY_TIMEOUT_S,
    DEFAULT_READY_TOLERANCE_MM,
    DEFAULT_TORQUE_LIMIT_NM,
    TORQUE_GUARD_HOLD,
    GripperTeleop,
    TeleopBusyError,
    check_ready,
    feedback_topic,
    ready_topic,
    teleop_topic,
)

log = logging.getLogger("liteteleop.grip.link")

__all__ = ["GripLink", "default_sdk_factory"]


def default_sdk_factory(channel: str, **kwargs: Any) -> Any:
    """构造随包的 `litegrip.LiteGrip`。导入放在函数里，测试可注入替身。"""
    import litegrip                                   # noqa: PLC0415

    return litegrip.LiteGrip(channel=channel, **kwargs)


def _zenoh_transport(role: str, key: str, port: int, host: Optional[str],
                     ready_key: Optional[str],
                     feedback_key: Optional[str]) -> Any:
    """建 zenoh 端；缺依赖时给一句能照做的报错，而不是 ModuleNotFoundError。"""
    try:
        from .zenoh_link import ZenohTeleopTransport  # noqa: PLC0415
    except ImportError as e:                          # pragma: no cover - env dependent
        raise ImportError(
            "遥操的 zenoh 链路需要 eclipse-zenoh —— 用 "
            "`pip install eclipse-zenoh` 安装") from e
    return ZenohTeleopTransport(role, key, port=port, host=host,
                                ready_key=ready_key,
                                feedback_key=feedback_key)


class GripLink:
    """`GripWorker` 眼里的「夹爪」：SDK 硬件原语 + 本仓遥操引擎。

    未定义的方法/属性全部转发给底层 `LiteGrip`（`connect`、
    `load_calibration`、`config`、`enable`、`is_connected` …），所以
    `GripWorker` 不需要知道 SDK 的遥操 API 已经不存在了。

    Args:
        channel: CAN 通道（`can0` / `can1`）。
        sdk_factory: 仅测试用 —— `(channel, **kwargs) -> SDK`。
        transport_factory: 仅测试用 ——
            `(role, key, port, host, ready_key, feedback_key) -> TeleopTransport`。
        **sdk_kwargs: 原样传给 SDK（生产路径只有 `disable_on_disconnect=False`）。
    """

    def __init__(self, channel: str, *,
                 sdk_factory: Optional[Callable[..., Any]] = None,
                 transport_factory: Optional[Callable[..., Any]] = None,
                 **sdk_kwargs: Any) -> None:
        self._transport_factory = transport_factory or _zenoh_transport
        self._sdk = (sdk_factory or default_sdk_factory)(channel, **sdk_kwargs)
        self._teleop: Optional[GripperTeleop] = None
        self._teleop_transport: Optional[Any] = None
        #: 主端的常驻发布端。⚠ 不能每次会话重建：重建会占着端口，且
        #: publisher↔subscriber 的匹配会时有时无（上游实测 12 次重启 5 次失败）。
        self._teleop_pub: Optional[Any] = None
        self._session_lock = threading.Lock()
        self._session_owner: Optional[str] = None

    # ── 透明转发到 SDK ────────────────────────────────────────────────

    def __getattr__(self, name: str) -> Any:
        # `_sdk` 在 __init__ 里赋值；避免构造未完成时的递归。
        sdk = self.__dict__.get("_sdk")
        if sdk is None:
            raise AttributeError(name)
        return getattr(sdk, name)

    # ── 遥操引擎要的「gripper」原语 ───────────────────────────────────

    def send_mit_frame(self, q: float, kp: float, kd: float,
                       dq: float = 0.0, tau: float = 0.0) -> bool:
        """发一帧 MIT。上游 v1.3.1 的公开方法，新版 SDK 收成了
        `_send_mit_frame` —— 它正是新版 `follow_gripper_distance()` 内部用的
        同一条原语，语义不变（返回 False 时原因在 `last_send_error`）。"""
        return bool(self._sdk._send_mit_frame(q=q, kp=kp, kd=kd, dq=dq, tau=tau))

    def exit_zero_gravity(self) -> None:
        """退出零重力：按当前角度、标定增益补发**一帧**持位（与 v1.3.1 的
        `_hold_position()` 同款）。不是持续持位 —— 电机在帧流停止后自锁。"""
        sdk = self._sdk
        if not (sdk.is_connected and sdk.is_enabled):
            return
        q = sdk.get_state(wait=False).position_rad
        sdk._send_mit_frame(q=q, kp=sdk.config.kp, kd=sdk.config.kd)
        log.info("零重力已退出：按当前角度补发一帧持位")

    # ── 会话槽 ────────────────────────────────────────────────────────

    def _claim(self) -> None:
        with self._session_lock:
            if self._session_owner is not None:
                raise TeleopBusyError(
                    f"已有会话在运行 ({self._session_owner}) —— "
                    "遥操同一时刻只能有一个")
            self._session_owner = "teleop"

    def _release(self) -> None:
        with self._session_lock:
            if self._session_owner == "teleop":
                self._session_owner = None

    # ── teleop_*：GripWorker 的接口 ───────────────────────────────────

    def _require_fresh_enabled(self) -> None:
        """Refuse to start on a motor that only *was* enabled.

        ``sdk.is_enabled`` records that ``enable()`` once returned True.  A
        DM4310 latches a communication-loss fault (err=0x0D) after roughly
        400 ms without frames and then ignores MIT frames, while that flag
        stays True.  Read a fresh status frame and require ``err == 1``; try
        one re-enable first, because ``enable()`` clears a latched fault.
        """
        sdk = self._sdk
        state = None
        for attempt in range(2):
            try:
                refresh = getattr(sdk, "refresh_status", None)
                if refresh is not None:
                    refresh()
                state = sdk.get_state(wait=False)
            except Exception as e:                # noqa: BLE001
                raise NotInitializedError(
                    f"读不到夹爪状态，拒绝启动遥操：{e}") from e
            if getattr(state, "error_code", None) == 1:
                return
            if attempt == 0:
                try:
                    sdk.enable()
                except Exception as e:            # noqa: BLE001
                    raise NotInitializedError(
                        f"夹爪重新使能失败，拒绝启动遥操：{e}") from e
        code = getattr(state, "error_code", None)
        raise NotInitializedError(
            f"夹爪当前不是使能状态（err={code}），拒绝启动遥操 —— "
            "电机可能锁存了通信丢失/故障；检查供电与 CAN 后重新使能。")

    def teleop_start(
        self,
        mode: str,
        *,
        transport: Optional[Any] = None,
        link: str = "zenoh",
        host: Optional[str] = None,
        port: int = DEFAULT_GRIP_PORT,
        grip_id: str = DEFAULT_GRIP_ID,
        kp: Optional[float] = None,
        kd: Optional[float] = None,
        align: bool = True,
        align_speed_mm_s: float = DEFAULT_ALIGN_SPEED_MM_S,
        watchdog_s: float = 0.2,
        dq_max: float = DEFAULT_DQ_MAX,
        torque_limit_nm: float = DEFAULT_TORQUE_LIMIT_NM,
        torque_guard_action: str = TORQUE_GUARD_HOLD,
        lead_cap_mm: float = DEFAULT_LEAD_CAP_MM,
        require_ready: bool = True,
        ready_timeout_s: float = DEFAULT_READY_TIMEOUT_S,
        ready_tolerance_mm: float = DEFAULT_READY_TOLERANCE_MM,
        ready_period_s: float = DEFAULT_READY_PERIOD_S,
        force_feedback: bool = False,
        feedback_gain_nm_per_n: float = DEFAULT_FEEDBACK_GAIN_NM_PER_N,
        feedback_threshold_n: float = DEFAULT_FEEDBACK_THRESHOLD_N,
        feedback_max_tau_nm: float = DEFAULT_FEEDBACK_MAX_TAU_NM,
        feedback_damping: float = DEFAULT_FEEDBACK_DAMPING,
        feedback_timeout_s: float = DEFAULT_FEEDBACK_TIMEOUT_S,
        rate_hz: float = 50.0,
    ) -> dict:
        """启动一侧遥操。参数语义与上游 `LiteGrip.teleop_start` 完全一致。"""
        sdk = self._sdk
        if mode not in ("master", "slave"):
            raise ValueError(f"mode 必须是 'master'/'slave'，收到 {mode!r}")
        if not sdk.is_connected:
            raise NotInitializedError("夹爪未连接")
        if not sdk.is_enabled:
            raise NotInitializedError("夹爪未使能")
        self._require_fresh_enabled()
        check_ready(sdk.config)
        if self._teleop is not None and self._teleop.is_running:
            raise TeleopBusyError("遥操已经在运行")
        self._claim()

        created_transport = None
        try:
            key = teleop_topic(grip_id)
            ready_key = ready_topic(grip_id)
            # 无论是否启用，三条 key 都声明：主端端点是常驻的，key 集合不能
            # 中途改变；未用的 key 不花钱，下一次打开力反馈就能直接用。
            feedback_key = feedback_topic(grip_id)

            if transport is None:
                if link == "zenoh":
                    if mode == "master":
                        transport = self._open_teleop_pub(
                            port, key, ready_key, feedback_key)
                    else:
                        transport = self._transport_factory(
                            "slave", key, port, host, ready_key, feedback_key)
                        created_transport = transport
                elif link == "udp":
                    from .teleop import UdpTeleopTransport  # noqa: PLC0415

                    if host is None:
                        raise ValueError("udp 链路必须给 host")
                    addr = f"{host}:{port}"
                    transport = (UdpTeleopTransport(pub_addr=addr)
                                 if mode == "master"
                                 else UdpTeleopTransport(bind_addr=addr))
                    created_transport = transport
                else:
                    raise ValueError(f"link 必须是 'zenoh' 或 'udp'，收到 {link!r}")

            manager = GripperTeleop(
                self, transport, mode, key,
                rate_hz=rate_hz, kp=kp, kd=kd, align=align,
                align_speed_mm_s=align_speed_mm_s,
                watchdog_s=watchdog_s, dq_max=dq_max,
                torque_limit_nm=torque_limit_nm,
                torque_guard_action=torque_guard_action,
                lead_cap_mm=lead_cap_mm,
                ready_topic=ready_key, require_ready=require_ready,
                ready_timeout_s=ready_timeout_s,
                ready_tolerance_mm=ready_tolerance_mm,
                ready_period_s=ready_period_s,
                force_feedback=force_feedback,
                feedback_topic=feedback_key,
                feedback_gain_nm_per_n=feedback_gain_nm_per_n,
                feedback_threshold_n=feedback_threshold_n,
                feedback_max_tau_nm=feedback_max_tau_nm,
                feedback_damping=feedback_damping,
                feedback_timeout_s=feedback_timeout_s)
            manager.start()
        except BaseException:
            self._release()
            if created_transport is not None:
                try:
                    created_transport.close()
                except Exception:                     # noqa: BLE001
                    log.debug("遥操端关闭失败", exc_info=True)
            raise

        self._teleop = manager
        self._teleop_transport = created_transport
        return manager.status()

    def teleop_stop(self, timeout: float = 2.0) -> dict:
        """停止遥操并交接持位；**不失能**。主端常驻发布端不在这里关。"""
        manager = self._teleop
        if manager is None:
            return {"active": False, "mode": None}
        manager.stop(timeout=timeout)
        self._teleop = None
        self._release()
        if self._teleop_transport is not None:
            try:
                self._teleop_transport.close()
            except Exception:                         # noqa: BLE001
                log.debug("遥操端关闭失败", exc_info=True)
            self._teleop_transport = None
        return manager.status()

    def teleop_status(self) -> dict:
        """当前会话快照；没有会话时只返回 `{"active": False, "mode": None}`。"""
        if self._teleop is None:
            return {"active": False, "mode": None}
        return self._teleop.status()

    # ── 常驻发布端 / 断开 ─────────────────────────────────────────────

    def _open_teleop_pub(self, port: int, key: str,
                         ready_key: Optional[str],
                         feedback_key: Optional[str]) -> Any:
        if self._teleop_pub is None:
            self._teleop_pub = self._transport_factory(
                "master", key, port, None, ready_key, feedback_key)
        return self._teleop_pub

    def _close_teleop_pub(self) -> None:
        pub, self._teleop_pub = self._teleop_pub, None
        if pub is not None:
            try:
                pub.close()
            except Exception:                         # noqa: BLE001
                log.debug("常驻发布端关闭失败", exc_info=True)

    def disconnect(self) -> None:
        """收尾顺序：停遥操（交接持位）→ 关 zenoh → 断 CAN（是否失能由 SDK
        的 `disable_on_disconnect` 决定）。"""
        if self._teleop is not None:
            try:
                self.teleop_stop()
            except Exception:                         # noqa: BLE001
                log.exception("停止遥操失败")
        self._close_teleop_pub()
        self._sdk.disconnect()
