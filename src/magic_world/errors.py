"""Magic World 的异常类型。"""

from __future__ import annotations


class MagicWorldError(Exception):
    """所有可预期、面向用户错误的基类。"""


class ValidationError(MagicWorldError):
    """输入或数据不满足业务约束。"""


class NotFoundError(MagicWorldError):
    """请求的资源（机会、任务等）不存在。"""


class NotInitializedError(MagicWorldError):
    """世界尚未初始化（缺少 var/world.json）。"""


class LockError(MagicWorldError):
    """世界锁相关错误。"""


class LockBusyError(LockError):
    """世界锁被其他进程或另一个 tick 占用。"""

