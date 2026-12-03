"""Guard the test environment's logging propagation.

ROS 2's ``launch_testing`` pytest plugin replaces the global logger class with
``LaunchLogger``, whose ``__init__`` sets ``propagate = False``. Any logger
created afterwards stops reaching root, so ``caplog`` sees nothing. ``conftest``
restores the standard class; this test keeps that fix from regressing.
"""
from __future__ import annotations

import logging

from liteteleop import servo


def test_loggers_propagate_under_third_party_pytest_plugins():
    assert logging.getLoggerClass() is logging.Logger
    assert servo.log.propagate is True
