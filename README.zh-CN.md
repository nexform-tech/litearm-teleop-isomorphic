# litearm-teleop-isomorphic（中文版）

本文说明如何在两台 LiteArm 机械臂上跑同构（主从）遥操作，以及不按规矩来会踩到什么。
首次启动那两个进程之前，请先读完本文。

> 英文版是权威版本：[README.md](README.md)。两者内容不一致时，以英文版为准。

## 这是什么

LiteArm 机械臂系列的同构遥操作。人手在零重力模式下拖动主臂，从臂经 zenoh 点对点链路跟随。
夹爪也可以在**同一台电脑**上遥操，走自己的 CAN 总线和自己的链路。

## 状态

主臂链路与夹爪链路都已实现。主臂链路已在真机验证；夹爪链路尚未验证。

离线测试覆盖：线协议编解码、zenoh 点对点链路、纯逻辑安全层，以及固件侧的 `joint_follow`
（`0x08`）伺服环。夹爪遥操在本仓的中间层 `liteteleop/grip_link/`，它只调用随包 SDK 的
硬件原语（连接、标定、使能、读状态、发一帧 MIT）；离线测试覆盖这一层以及把它的状态
翻成界面的薄 worker。

## 用法

跑两个进程，一个臂一个。两条臂通常都接在**同一台电脑**上，所以两个进程都在这台机器上跑，
对端地址默认就是本机回环（`127.0.0.1`）。臂链路与夹爪链路相互独立：各自的总线、
各自的 zenoh 会话、各自的端口（`--jport`，臂默认 17447；`--gport`，夹爪默认 17448）、
各自的话题、界面上各自的开关。

```bash
# 主臂进程：臂以零重力模式被人手拖动；夹爪同理
python -m liteteleop --role master --cdc /dev/ttyACM0 --gcan can0

# 从臂进程：订阅并跟随
python -m liteteleop --role slave  --cdc /dev/ttyACM1 --gcan can1
```

只有两个进程分跑在**不同机器**上时才需要传 `--peer` / `--gpeer`。默认回环，是因为把
某个固定网段的地址写死之后，一换网段链路就收不到帧。

夹爪链路用话题 `litearm/v4/{grip_id}/gripper_teleop` 和 32 字节大端帧
`(openness, position_mm, force_n, timestamp)`，真正驱动从端的是 `openness ∈ [0,1]`。
帧与环都在本仓的 `liteteleop/grip_link/`；随包 SDK 只提供 CAN 与电机原语。
**不传 `--gcan` 就不启用夹爪遥操**，这也是默认状态。

夹爪遥操的各个字段 —— 对端、端口、夹爪 ID、align、力矩上限 —— 是在**点「启动夹爪遥操」
那一刻**读的，不是建 worker 时读的。改完端口再启动一次，新端口即生效；会话跑起来之后
这些字段不再重读，要改就停下来重开。

从端力矩上限**默认 0，即关闭判定**：从端是纯位置跟随，碰到工件不会切换控制模式，夹取时
不会顿一下。设成非零才开启保护：力矩超过上限时不再卸力，而是**以有界力矩继续压住工件**
（限力保持）—— worker 传 `torque_guard_action="hold"`，被夹住的物体不会再被顶开。上限要
按**打印件**的强度设，不是按夹爪型号。

臂 SDK 已经 **vendored 在 `liteteleop/_vendor/litearm/`，随本包发布**，不需要单独
安装；来源与 re-vendor 步骤见 `liteteleop/_vendor/litearm/VENDORED.md`。私有路径
让用户为其他项目装的 `litearm-python` 可以共存：worker 经
`arm_sdk.import_arm_sdk()` 导入随包副本，它会把该目录顶到 `sys.path` 最前，
并忽略已经加载的别的 `litearm`。要升级臂 SDK 就更新这份随包副本；本应用不会用
机器上装的那份。

夹爪 SDK 已经 **vendored 在 `litegrip/`，随本包发布**，不需要单独安装；来源与
re-vendor 步骤见 `litegrip/VENDORED.md`。不要另外 `pip install litegrip-python`：
同一个顶层包名的第二份发行版可能把随包副本盖掉。随包提交只提供硬件原语，
遥操不属于 SDK 契约，所以整目录替换 SDK 不会碰到遥操代码；
`grip_worker._REQUIRED_SDK_API` 列出中间层需要的原语，`import_grip_sdk()` 缺一个就拒绝启动。

worker 按这个顺序加载标定：`$LITEGRIP_CALIB`（设了就用它）→ 现场标定
`~/.litegrip/<channel>_calibration.json` → 随包 SDK 的**出厂标定**
（`litegrip/factory_calibration.json`）。出厂文件是参考机的几何；实际夹爪上量出来的
现场标定才是该用的那份。现场标定按 CAN 通道名存，重新插拔适配器后要确认它属于
这条总线上的夹爪，拿不准就把 `$LITEGRIP_CALIB` 指到明确的文件。

先把 CAN 总线拉起来。夹爪需要自己的总线（`can0` 或 `can1`），不是臂的 CDC 口：

```bash
sudo ip link set can0 type can bitrate 1000000 && sudo ip link set can0 up
```

## 适用范围

| | |
| --- | --- |
| 产品 | LiteArm 机械臂系列 |
| 本仓角色 | 同构主从遥操作栈 |
| 状态 | 臂与夹爪遥操均已实现；臂已真机验证，夹爪待验证 |

## 相关仓库

| 仓库 | 作用 |
| --- | --- |
| [litearm-teleop-vr](https://github.com/nexform-tech/litearm-teleop-vr) | VR 遥操作 |
| [litearm-ros2](https://github.com/nexform-tech/litearm-ros2) | ROS 2 驱动 |
| [litearm-ros1](https://github.com/nexform-tech/litearm-ros1) | ROS 1 驱动 |
| [litearm-python](https://github.com/nexform-tech/litearm-python) | Python SDK；本应用使用私有 vendored 副本 |
| [litegrip-python](https://github.com/nexform-tech/litegrip-python) | 夹爪 SDK；硬件原语（不含遥操） |
| [litearm-docs](https://github.com/nexform-tech/litearm-docs) | 产品文档 |

## 仓库规范

本仓遵循 NEXFORM ROBOTICS 的共享仓库规范：agent 操作规则见 [`.nexform-standards.json`](.nexform-standards.json)，
提交信息用 Conventional Commits，每次合入 `main` 由 semantic-release 自动打版本。
所有改动都走 pull request，直接推 `main` 被分支保护拦住。

## 已知陷阱

下面每一条都是实测或读源码得到的，每一条都让人花过时间。

### 运动与前馈

- **不要**把主臂实测的 `dq` 当作从臂的速度参考。在 `move_js` 里 `dq` 有两个身份。
- 它的**幅值**限制 `q_ref` 的走位速率，它的**值**又进电机速度前馈，即 `kd·(dq_ref − dq)`。
- 应当用参考生成器自己的输出。本仓的 `slew_target` 把它作为 `dq_cmd` 返回。
- **不要**拿常数顶上，那是凭空编造一个前馈力矩。
- 被限位钉住的轴会被置 `dq = 0`，等于冻结该轴。
- **不要**在这里信 `DEVELOPER_GUIDE.md`。它只说了 `dq`"不是 limit"，那是半句话。
- **不要**把 `dq` 前馈外推到没测过的量级。真机证据只覆盖到 0.5 rad/s，脚本写死了上限，实际峰值 0.032 rad/s。
- 遥操跑在 1~2 rad/s，而那个量级无人验证过。本仓的前馈系数是 server 的 11 倍（`kd` 11.0 对 `B` 1.0），server 的经验不能直接搬过来。
- **不要**调用 `set_speed()`，它经 `gov_ratio` 把走位速率整体缩小。

### 停止与持位

- **不要**把"停止遥操"和"急停"当成同一件事。急停是 `EMERGENCY`：它让所有轴失能，臂在重力下掉落。
- **不要**不收尾就结束会话。必须 `movej` 回当前位姿；只有 `movej` 到位后的 `ht_on` 态才真的托得住臂。
- **不要**以为停下来就稳了。没有 `movej`，臂会下垂，因为没有任何东西在补重力前馈。
- **不要**指望 `park()` 托住臂。它把 fail-soft 刚度拉回 1.0 倍（抵消那次 0.6 倍降刚度），但 `tau` 仍是 0，臂照样按 `G/mit_kp` 下垂。
- `park()` **不是** `request_stop` 的等价物。
- **不要**靠看门狗维持稳定持位。看门狗 fail-soft 是 0.6 倍刚度加 `tau = 0`：缓慢下垂，既不等于自由落体，也不等于稳住了。

### 硬件与环境

- **不要**让两个进程指向同一个 CDC 口。STM32 CDC 在 Linux 上不独占，第二个进程会静默分吃同一份字节流，而不是打不开口报错。
- **不要**在没写明哪块板卡的情况下引用 `speed_limit` 或 `hold_kp_gain` 的值。1J 台架和 7J 整臂有两张互斥的默认值表。
- 台架上 `speed_limit` 是 3.5，而 `hold_kp_gain` 没设，即 0。于是 `ht_on` 会下发 `kp = 0`，`movej` 交接反而掉力而不是持位。
- **不要**把不同固件或 SDK 版本混在同一条链路上，哪怕话题名是刻意共用的。格式一旦分叉，共用的话题名会让两端静默解错。

### 依赖与收尾

- **不要**让 zenoh session 不做 `close()`，进程退出会永久挂死。
- **不要**在本应用里先 `import litearm` 再走 `arm_sdk.import_arm_sdk()`。
- 该助手会把私有目录 `liteteleop/_vendor/litearm/` 顶到 `sys.path` 最前，并替换进程里已加载的别的 `litearm`；用户自己的 `litearm-python` 不会被用到。
- **不要**直接改 `liteteleop/_vendor/litearm/` 下的文件。要改就 re-vendor（`liteteleop/_vendor/litearm/VENDORED.md`）；树哈希测试会在就地修改时变红。
- 要升级臂 SDK 就更新随包副本。在环境里安装或升级 `litearm-python` 不会改变本应用运行的版本。
- **不要**在本应用旁边再 `pip install litegrip-python`。SDK 已经 vendored 在 `litegrip/`；同名发行版或 `sys.path` 里的一项都可能把随包副本盖掉，决定这次加载的是哪份标定。
- **不要**用往 `sys.path` 塞目录来代替随包副本。应当走 `grip_worker.import_grip_sdk()`：它导入随包副本，并拒绝来自 `litegrip/` 之外的 `litegrip`。
- **不要**直接改 `litegrip/` 下的文件。要改就 re-vendor（`litegrip/VENDORED.md`）；树哈希测试会在就地修改时变红。
- **不要**在本应用里用无参 `load_calibration()` 加载夹爪标定。无参形式按 `channel` 过滤，`channel` 字段写了别的总线的文件会被跳过；要显式传 `grip_worker.calibration_path_for(channel)`。
- **不要**在两臂接同一台电脑时把 `--peer` / `--gpeer` 填成局域网地址。默认是回环；写死某个网段的地址只会得到一条收不到帧的链路。
- **不要**以为 `LiteGrip.close()` 是断开。它是合爪；断链是 `disconnect()`。
- **不要**在想让夹爪继续夹住时，让 `disable_on_disconnect` 留在默认值。它默认 `True`，所以 `disconnect()` 会先失能，把正夹着的东西松掉。要显式传 `False`。
- **不要**把"拒掉未标定夹爪"这件事交给遥操层。`GripLink.teleop_start` 确实会查，但那是在调用方**已经使能**之后。要先查 —— `grip_worker.check_ready()` —— 未标定的夹爪绝不上电。
- **不要**把无会话的 `teleop_status()` 当成一份快照。它只返回 `{"active": False, "mode": None}`；`topic`、`openness`、`frames` 这些状态键只有会话在跑时才有。拿它覆盖上一帧读数会把界面清零。

### 读代码

- **不要**按行号引用固件或 SDK 的事实，行号会漂：`clampf` 在 716 和 722 之间移动过，`watchdog_kick` 在 725 和 733 之间。
- 条件编译表也容易让人读错表。应当按**符号**引用。

## 许可证

Copyright © 2026 NEXFORM ROBOTICS。以 [Apache License 2.0](LICENSE) 授权。
