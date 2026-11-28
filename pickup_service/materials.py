"""读取并校验本地合成资料。

所有编号、地址和身份均为演练专用；这里不接收、也不保存真实证件或生物特征。
"""
import json
from pathlib import Path

_COLLECTIONS = ("adults", "pupils", "relationships", "requests", "observations")


class Materials:
    def __init__(self, root=None):
        self.root = Path(root) if root else Path(__file__).resolve().parent.parent / "materials"
        self.catalog = self._read("catalog")
        self._tables = {name: self._read(name) for name in self.catalog}

    def _read(self, name):
        return json.loads((self.root / f"{name}.json").read_text(encoding="utf-8"))

    def rows(self, name):
        return self._tables[name]

    def table(self, name):
        return {row["id"]: row for row in self._tables[name]}

    def require_references(self):
        """核对目录里声明的外部引用都指向已登记编号。"""
        indexes = {name: set(self.table(name)) for name in _COLLECTIONS}
        for name, spec in self.catalog.items():
            for row in self._tables[name]:
                for field, target in spec.get("references", {}).items():
                    if row[field] and row[field] not in indexes[target]:
                        raise ValueError(f"{name}.{row['id']}.{field}={row[field]!r} 未在 {target} 登记")
                for field, target in spec.get("optional_references", {}).items():
                    if row[field] and row[field] not in indexes[target]:
                        raise ValueError(f"{name}.{row['id']}.{field}={row[field]!r} 未在 {target} 登记")
        return self
