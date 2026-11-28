"""会话、演练状态与审计记录的保存。

只保存合成编号和分钟数；不接收真实证件、照片或其他生物特征。
"""
import json
from datetime import datetime
from pathlib import Path

from .engine import Context
from .materials import Materials


def minute_of_day(moment=None):
    moment = moment or datetime.now()
    return moment.hour * 60 + moment.minute


class Store:
    def __init__(self, materials_root=None, state_path=None, clock=minute_of_day):
        self.materials = Materials(materials_root).require_references()
        self.state_path = Path(state_path) if state_path else None
        self.clock = clock
        self.verifications = []
        self.withdrawals = []
        self.requests = []
        self.observations = []
        self.actions = []
        self.tickets = []
        self.decisions = []
        if self.state_path and self.state_path.exists():
            self._load()

    # ---- 读取 -------------------------------------------------------
    def now(self):
        return self.clock()

    def base(self, name):
        return self.materials.table(name)

    def all_requests(self):
        return list(self.materials.rows("requests")) + self.requests

    def all_observations(self):
        return list(self.materials.rows("observations")) + self.observations

    def context(self, at):
        return Context(
            pupils=dict(self.materials.table("pupils")),
            adults=dict(self.materials.table("adults")),
            relationships=list(self.materials.rows("relationships")),
            requests=self.all_requests(),
            observations=self.all_observations(),
            verifications=self.verifications,
            withdrawals=self.withdrawals,
            at=at,
            actions=self.actions,
            decisions=self.decisions,
        )

    # ---- 生成编号 ---------------------------------------------------
    def _next(self, prefix, existing):
        used = {row["id"] for row in existing}
        n = 1
        while f"{prefix}-{n}" in used:
            n += 1
        return f"{prefix}-{n}"

    def new_verification(self, adult, at):
        row = {"id": self._next("V", self.verifications), "adult": adult, "at": at}
        self.verifications.append(row)
        self.save()
        return row

    def new_request(self, pupil, guardian, adult, venue, created_at, limit_at):
        row = {
            "id": self._next("D", [{"id": r["id"]} for r in self.all_requests()]),
            "pupil": pupil,
            "guardian": guardian,
            "adult": adult,
            "venue": venue,
            "created_at": created_at,
            "limit_at": limit_at,
        }
        self.requests.append(row)
        self.save()
        return row

    def new_observation(self, source, observed_at, kind, pupil, adult="", venue="", related=""):
        existing = [{"id": o["id"]} for o in self.all_observations()]
        row = {
            "id": self._next("X", existing),
            "source": source,
            "observed_at": observed_at,
            "received_at": self.now(),
            "kind": kind,
            "pupil": pupil,
            "adult": adult,
            "venue": venue,
            "related": related,
        }
        self.observations.append(row)
        self.save()
        return row

    def new_ticket(self, pupil, subject, detail, evidence):
        row = {
            "id": self._next("C", self.tickets),
            "pupil": pupil,
            "subject": subject,
            "detail": detail,
            "evidence": evidence,
            "owner": "supervisor",
            "status": "open",
        }
        self.tickets.append(row)
        self.save()
        return row

    def replay_after(self):
        """写入事实后重新按发生时间重放。"""
        return self.context(self.now()).replay()

    # ---- 保存 -------------------------------------------------------
    def save(self):
        if not self.state_path:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "verifications": self.verifications,
            "withdrawals": self.withdrawals,
            "requests": self.requests,
            "observations": self.observations,
            "actions": self.actions,
            "tickets": self.tickets,
            "decisions": self.decisions,
        }
        self.state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def _load(self):
        payload = json.loads(self.state_path.read_text(encoding="utf-8"))
        for name in ("verifications", "withdrawals", "requests", "observations",
                     "actions", "tickets", "decisions"):
            setattr(self, name, payload.get(name, []))
