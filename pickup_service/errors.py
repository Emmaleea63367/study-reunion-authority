"""办理被拒绝时对外说明的原因。"""


class Refused(Exception):
    """一次办理没有发生；facts 说明是哪一道核对拦住了它。"""

    def __init__(self, code, message, **facts):
        super().__init__(message)
        self.code = code
        self.message = message
        self.facts = facts

    def to_dict(self):
        return {"outcome": "refused", "reason": self.code, "message": self.message, **self.facts}


class NotAuthorized(Refused):
    """调用者不具备该角色或该范围的操作权限。"""

    def __init__(self, message="当前身份不能办理这项操作", **facts):
        super().__init__("not_authorized", message, **facts)
