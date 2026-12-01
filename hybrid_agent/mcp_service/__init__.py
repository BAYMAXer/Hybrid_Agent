"""MCP 服务：任务队列、Agent runner 与工具定义。"""

from .server import SERVICE_VERSION, ServiceBundle, build_service
from .tasks import TaskCancelled, TaskManager, TaskRecord

__all__ = ["SERVICE_VERSION", "ServiceBundle", "build_service",
           "TaskCancelled", "TaskManager", "TaskRecord"]
