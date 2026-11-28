"""服务台按角色办理的入口与状态存储。"""

from .errors import NotAuthorized, Refused
from .service import Actor, Service
from .store import Store

__all__ = ["Actor", "Service", "Store", "NotAuthorized", "Refused"]
