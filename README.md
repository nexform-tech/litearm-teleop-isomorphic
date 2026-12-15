# litearm-teleop-isomorphic

How to run leader-follower (isomorphic) teleoperation on a pair of LiteArm arms,
and what will bite you if you improvise. Read this before running the two
processes for the first time.

Isomorphic teleoperation for the LiteArm robotic manipulator series. A human
drags the leader arm in zero gravity; the follower arm tracks it over a zenoh
point-to-point link. A gripper can be teleoperated over the same pair of
machines, on its own bus and its own link.

Chinese translation: [README.zh-CN.md](README.zh-CN.md). This file is the
authoritative one; where the two disagree, this one wins.

## Status

The arm path and the gripper path are both implemented. The arm path has been
validated on hardware; the gripper path has not.

Implemented and covered by the offline suite: the wire protocol codec, the zenoh
point-to-point link, the pure-logic safety layer, and the firmware `joint_follow`
(`0x08`) servo loop. Gripper teleoperation lives in this repository's middle
layer, `liteteleop/grip_link/`, which drives the vendored SDK's hardware
primitives (connect, calibrate, enable, read state, send one MIT frame). The
offline suite covers that layer and the worker that maps its status into the UI.

## Usage

Run two processes, one per arm. Both arms normally connect to the same computer,
so both processes run there and the peer address defaults to loopback
(`127.0.0.1`). The arm link and the gripper link are independent: separate CAN
buses, separate zenoh sessions, separate ports (`--jport`, default 17447 for the
arm; `--gport`, default 17448 for the gripper), separate topics, separate
toggles in the UI.

```bash
# Leader process: the arm is hand-dragged in zero gravity; the gripper likewise.
python -m liteteleop --role master --cdc /dev/ttyACM0 --gcan can0

# Follower process: subscribes and follows.
python -m liteteleop --role slave  --cdc /dev/ttyACM1 --gcan can1
```

Pass `--peer` and `--gpeer` only when the two processes run on separate
machines; the default is loopback because a fixed LAN address breaks as soon as
the subnet changes.

The gripper link uses the topic `litearm/v4/{grip_id}/gripper_teleop` and the
32-byte big-endian frame `(openness, position_mm, force_n, timestamp)`, where
`openness ∈ [0,1]` drives the follower. The frame and the loop live in
`liteteleop/grip_link/`; the vendored SDK supplies only the CAN and motor
primitives. Omit `--gcan` to leave gripper teleoperation off; that is the
default.

The gripper teleoperation fields — peer, port, grip ID, align, and torque limit
— are read when you start gripper teleoperation, not when the worker is built.
Edit the port and start again, and the new port applies; the fields are not
re-read while a session runs, so stop and start to change them.

The follower torque limit is **0 by default**, which turns the guard off: the
follower is a pure position follower, so contact does not switch control modes
and the grip does not jolt. Set a non-zero limit to protect a fragile printed
part: above it the follower stops following and **holds the part at a bounded
torque** (限力保持) instead of going slack, because the worker passes
`torque_guard_action="hold"`. Choose the limit for the part, not the gripper
model.

The arm SDK is vendored in `liteteleop/_vendor/litearm/` and ships with this
package; there is no separate install step. Provenance and the re-vendor
procedure are in `liteteleop/_vendor/litearm/VENDORED.md`. The private path lets
a `litearm-python` you installed for other work coexist: the worker imports the
vendored copy through `arm_sdk.import_arm_sdk()`, which puts that directory first
on `sys.path` and ignores any other `litearm` already loaded. To update the arm
SDK, update the vendored copy; this application never uses the installed one.

The gripper SDK is vendored in `litegrip/` and ships with this package; there is
no separate install step. Provenance and the re-vendor procedure are in
`litegrip/VENDORED.md`. Do not `pip install litegrip-python` alongside it: a
second distribution of the same top-level package can shadow the vendored copy.
The vendored commit exposes hardware primitives only; teleoperation is not part
of the SDK contract, so the SDK can be replaced without touching the teleop
code. `grip_worker._REQUIRED_SDK_API` lists the primitives the middle layer
needs, and `import_grip_sdk()` refuses a copy that lacks any of them.

The worker loads the calibration in this order: `$LITEGRIP_CALIB` when set, then
the site calibration `~/.litegrip/<channel>_calibration.json`, then the factory
calibration bundled with that SDK (`litegrip/factory_calibration.json`). The
factory file is the reference unit's geometry; a site calibration measured on the
actual gripper is the one to use. The site file is keyed by CAN channel name, so
after re-plugging adapters confirm it belongs to the unit on that bus, or point
`$LITEGRIP_CALIB` at the right file.

Bring the CAN bus up first. The gripper needs its own bus (`can0` or `can1`), not
the arm's CDC port:

```bash
sudo ip link set can0 type can bitrate 1000000 && sudo ip link set can0 up
```

## Scope

| | |
| --- | --- |
| Product | LiteArm robotic manipulator series |
| Repository role | Isomorphic leader-follower teleoperation stack |
| Status | Arm and gripper teleoperation implemented; arm validated on hardware, gripper pending |

## Related repositories

| Repository | Role |
| --- | --- |
| [litearm-teleop-vr](https://github.com/nexform-tech/litearm-teleop-vr) | VR teleoperation |
| [litearm-ros2](https://github.com/nexform-tech/litearm-ros2) | ROS 2 driver |
| [litearm-ros1](https://github.com/nexform-tech/litearm-ros1) | ROS 1 driver |
| [litearm-python](https://github.com/nexform-tech/litearm-python) | Python SDK; this app uses a private vendored copy |
| [litegrip-python](https://github.com/nexform-tech/litegrip-python) | Gripper SDK; hardware primitives (no teleop) |
| [litearm-docs](https://github.com/nexform-tech/litearm-docs) | Product documentation |

## Repository standards

This repository follows the shared NEXFORM ROBOTICS repository standards: the
agent operating rules in [`.nexform-standards.json`](.nexform-standards.json), Conventional Commits, and
automated semantic-release versioning on every merge to `main`. All changes land
through a pull request; direct pushes to `main` are blocked by branch protection.

## Known traps

Every entry below was observed, in source or on hardware, and each one has cost
someone time. This is the only copy; the internal design notes it was once
condensed from are not published.

### Motion and feedforward

- Do not feed the leader's measured `dq` as the follower's velocity reference. In `move_js`, `dq` has two roles.
- Its magnitude caps the slew rate of `q_ref`, **and** its value enters the motor's velocity feedforward as `kd·(dq_ref − dq)`.
- Use the reference generator's own output instead. This repository's `slew_target` returns it as `dq_cmd`.
- Do not substitute a constant for it. That fabricates a feedforward torque.
- An axis pinned by a limit gets `dq = 0`, which freezes it.
- Do not trust `DEVELOPER_GUIDE.md` here. It states only that `dq` is "not a limit", which is half the story.
- Do not extrapolate the `dq` feedforward beyond what was measured. The hardware evidence covers up to 0.5 rad/s only; the script capped it and the actual peak was 0.032 rad/s.
- Teleoperation runs at 1–2 rad/s and nobody has verified that range. This repository's coefficient is 11x the server's (`kd` 11.0 against `B` 1.0), so the server's experience does not carry over.
- Do not call `set_speed()`. It scales the slew rate down globally through `gov_ratio`.

### Stopping and holding

- Do not treat "stop teleoperation" and "emergency stop" as the same action. Emergency stop is `EMERGENCY`: it disables every axis and the arm falls under gravity.
- Do not end a session without a `movej` back to the current pose. Only the `ht_on` state after `movej` reaches its target actually holds the arm.
- Do not expect a bare stop to hold either. Without `movej` the arm sags, because nothing supplies the gravity feedforward.
- Do not expect `park()` to hold the arm. It restores the fail-soft stiffness to 1.0x, undoing the 0.6x reduction, but `tau` stays zero, so the arm still sags by `G/mit_kp`.
- `park()` is not an equivalent of `request_stop`.
- Do not rely on the watchdog for a stable hold. Watchdog fail-soft is 0.6x stiffness with `tau = 0`: a slow sag, not a free fall and not a hold.

### Hardware and environment

- Do not aim two processes at one CDC port. STM32 CDC is not exclusive on Linux, so a second process silently consumes the same byte stream instead of failing to open it.
- Do not quote a `speed_limit` or `hold_kp_gain` value without stating which board it came from. The 1J bench and the 7J arm have two mutually exclusive default tables.
- On the bench, `speed_limit` is 3.5 and `hold_kp_gain` is unset, which means 0. So `ht_on` sends `kp = 0` there and the `movej` handover loses force instead of holding.
- Do not mix firmware or SDK versions across the link, even though the topic keys are deliberately shared with the server.
- Once the formats diverge, a shared key makes both ends decode the wrong thing without any error.

### Dependencies and cleanup

- Do not let a zenoh session go without `close()`. The process hangs permanently at exit.
- Do not import `litearm` before calling `arm_sdk.import_arm_sdk()`.
- That helper puts the private `liteteleop/_vendor/litearm/` first on `sys.path` and replaces any other `litearm` already loaded, so a user's own `litearm-python` is never used.
- Do not edit files under `liteteleop/_vendor/litearm/`. Re-vendor instead (`liteteleop/_vendor/litearm/VENDORED.md`); the tree-hash test fails on a local edit.
- To update the arm SDK, update the vendored copy. Installing or upgrading `litearm-python` in the environment does not change what this application runs.
- Do not `pip install litegrip-python` beside this application. The SDK is vendored in `litegrip/`; a same-named distribution or a `sys.path` entry can shadow it and decide which calibration loads.
- Do not add a checkout to `sys.path` either. Use `grip_worker.import_grip_sdk()`; it imports the vendored copy and rejects a `litegrip` imported from outside `litegrip/`.
- Do not edit files under `litegrip/`. Re-vendor instead (`litegrip/VENDORED.md`); the tree-hash test fails on a local edit.
- Do not call argument-less `load_calibration()` here. It filters by `channel`, so a file whose `channel` field names a different bus is skipped; pass `grip_worker.calibration_path_for(channel)` instead.
- Do not point `--peer` or `--gpeer` at a LAN address when both arms are on one computer. The default is loopback; a subnet-specific address silently produces a link that receives no frames.
- Do not expect `LiteGrip.close()` to disconnect. It closes the jaws; `disconnect()` drops the link.
- Do not leave `disable_on_disconnect` at its default when you want the gripper to keep holding. It defaults to `True`, so `disconnect()` disables the motors first.
- That drops whatever is being gripped. Pass `False` explicitly.
- Do not let the teleop layer refuse an uncalibrated gripper. `GripLink.teleop_start` checks, but only after the caller enabled the motors. Check first, in `grip_worker.check_ready()`.
- Do not read a sessionless `teleop_status()` as a snapshot. It returns only `{"active": False, "mode": None}` — no `topic`/`frames` yet. Overwriting the readout with it zeroes the UI.

### Reading the codebase

- Do not cite firmware or SDK facts by line number. They drift: `clampf` moved between 716 and 722, and `watchdog_kick` between 725 and 733.
- Conditional-compilation tables also invite reading the wrong one. Cite by symbol.
- Cite by symbol instead.

## License

Copyright © 2026 NEXFORM ROBOTICS. Licensed under the
[Apache License 2.0](LICENSE).
