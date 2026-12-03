"""测试也走 `liteteleop.arm_sdk.import_arm_sdk()` —— 与真实启动同一条导入路径。

⚠ 为什么必须有这个文件：`pytest` **不经过** `liteteleop.__main__`，入口处那次调用
   对测试不生效。这里主动调一次：它把 `_vendor` 顶到 `sys.path` 最前，并清掉内存里
   可能已经导入的另一份 `litearm`，所以测试加载的也是随包副本 ——
   site-packages 里用户自己的 `litearm-python` 不会被用到。
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# ⚠ ROS 2 的 `launch_testing` pytest 插件（pytest11 entry point）在导入时执行
#   `launch.logging.reset()`，把全局 logger 类换成 `LaunchLogger` —— 它的
#   `__init__` 设置 `propagate = False`（`launch/logging/__init__.py:471`）。
#   此后新建的 `liteteleop` logger 不再向 root 传播，`caplog` 收不到任何日志：
#   2026-12-03 在本机（装了 ROS Humble）实测，`test_align_warns_but_still_moves_on_a_large_slew`
#   因此失败，而 CI 的干净环境没有这个插件、测试是绿的。
#   这里恢复标准 logger 类，并把已经被 launch 创建的同包 logger 传播打开。
if logging.getLoggerClass() is not logging.Logger:
    logging.setLoggerClass(logging.Logger)
for _name, _logger in list(logging.Logger.manager.loggerDict.items()):
    if (_name == "liteteleop" or _name.startswith("liteteleop.")) \
            and isinstance(_logger, logging.Logger):
        _logger.propagate = True

from liteteleop.arm_sdk import import_arm_sdk  # noqa: E402

import_arm_sdk()
