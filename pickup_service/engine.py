"""按时间重放事实并计算接领权限。

这里只使用合成资料中的编号与分钟数。事实按 `observed_at` 生效，按
`received_at` 进入服务台的已知范围；因此晚到的回执不会改变已经发生的
交回，也不会让窗口在核对未完成时放人。
"""
from dataclasses import dataclass


INF = 10**9


def _time(value, default):
    return default if value in ("", None) else value


@dataclass
class Context:
    """某一时刻服务台已知的资料视图。"""

    pupils: dict
    adults: dict
    relationships: list
    requests: list
    observations: list
    verifications: list
    withdrawals: list
    at: int
    actions: list = None
    decisions: list = None

    def pupil(self, pupil_id):
        return self.pupils.get(pupil_id)

    def group_of(self, pupil_id):
        row = self.pupil(pupil_id)
        return row["group"] if row else None

    def adult(self, adult_id):
        return self.adults.get(adult_id)

    # ---- 身份与关系 -------------------------------------------------
    def verification(self, adult_id):
        """返回该成年人在本时刻之前最近一次本人核验。"""
        found = [v for v in self.verifications if v["adult"] == adult_id and v["at"] <= self.at]
        return max(found, key=lambda v: v["at"]) if found else None

    def relationships_between(self, adult_id, pupil_id, at=None):
        t = self.at if at is None else at
        return [
            r for r in self.relationships
            if r["adult"] == adult_id and r["pupil"] == pupil_id
            and _time(r["from_time"], 0) <= t < _time(r["until_time"], INF)
        ]

    def relationship_kind(self, adult_id, pupil_id, at=None):
        kinds = {r["kind"] for r in self.relationships_between(adult_id, pupil_id, at)}
        if "guardian" in kinds:
            return "guardian"
        if "contact" in kinds:
            return "contact"
        return ""

    def is_guardian(self, adult_id, pupil_id, at=None):
        return self.relationship_kind(adult_id, pupil_id, at) == "guardian"

    def active_adult(self, adult_id):
        row = self.adult(adult_id)
        return bool(row and row["status"] == "active")

    # ---- 限制与临时冻结 ---------------------------------------------
    def _obs_until(self, t, by_receipt=False):
        rows = [
            o for o in self.observations
            if _time(o["observed_at"], 0) <= t
            and (not by_receipt or _time(o["received_at"], 0) <= t)
        ]
        return rows

    def confirmed_at(self, t=None, by_receipt=True):
        """by_receipt=True 表示以服务台此刻已知为准；判断既往事实时用发生时间。"""
        t = self.at if t is None else t
        return [o for o in self._obs_until(t, by_receipt) if o["kind"] == "limited_confirmed"]

    def pending_at(self, t=None, by_receipt=True):
        """仍在冻结中、尚未被确认或逐人排除的临时限制。"""
        t = self.at if t is None else t
        rows = self._obs_until(t, by_receipt)
        pending = [o for o in rows if o["kind"] == "limited_pending"]
        confirmed = [
            o for o in rows if o["kind"] == "limited_confirmed"
        ]
        cleared = {o["id"]: set() for o in pending}
        for o in rows:
            if o["kind"] == "outside_pending_scope":
                targets = [o["related"]] if o["related"] else list(cleared)
                for target in targets:
                    if target in cleared:
                        cleared[target].add(o["pupil"])

        def closes(p, c):
            if c["related"]:
                return c["related"] == p["id"]
            # 未写关联的确认通知，只有对象完全一致时才视为关闭同一冻结。
            return bool(c["pupil"] and c["adult"] and c["pupil"] == p["pupil"] and c["adult"] == p["adult"])

        def is_closed(p):
            return any(closes(p, c) for c in confirmed)

        open_rows = [p for p in pending if not is_closed(p)]
        return [
            {
                "id": p["id"],
                "pupil": p["pupil"],
                "adult": p["adult"],
                "observed_at": p["observed_at"],
                "received_at": p["received_at"],
                "group": self.group_of(p["pupil"]) if p["pupil"] else None,
                "cleared_pupils": sorted(cleared.get(p["id"], set())),
            }
            for p in open_rows
        ]

    def pending_affecting(self, pupil_id, t=None, by_receipt=True):
        """该学员不能办理对外交回，只因尚未核清范围的同组冻结。"""
        pupil = self.pupil(pupil_id)
        blockers = []
        for item in self.pending_at(t, by_receipt):
            if pupil_id in item["cleared_pupils"]:
                continue
            if item["pupil"] and item["group"] is not None:
                if item["group"] == (pupil["group"] if pupil else None):
                    blockers.append(item)
            else:
                # 冻结只给出了一个边界不明的对象时，不能假定任何学员不受影响。
                blockers.append(item)
        return blockers

    def restriction_targets(self, row):
        """返回限制作用方式：pair / adult / pupil。"""
        if row["adult"] and row["pupil"]:
            return "pair"
        if row["adult"]:
            return "adult"
        if row["pupil"]:
            return "pupil"
        return "none"

    def restrictions_for(self, pupil_id, adult_id=None, t=None, by_receipt=True):
        found = []
        for row in self.confirmed_at(t, by_receipt):
            mode = self.restriction_targets(row)
            if mode == "pair" and row["pupil"] != pupil_id:
                continue
            if mode == "adult" and row["adult"] != adult_id:
                continue
            if mode == "pupil" and row["pupil"] != pupil_id:
                continue
            if mode == "none":
                continue
            if mode == "pair" and adult_id is not None and row["adult"] != adult_id:
                continue
            found.append(row)
        return found

    def restricted(self, pupil_id, adult_id=None, t=None, by_receipt=True):
        if adult_id is None:
            return bool(self.restrictions_for(pupil_id, None, t, by_receipt))
        return bool(self.restrictions_for(pupil_id, adult_id, t, by_receipt))

    # ---- 指定 -------------------------------------------------------
    def request(self, request_id):
        return next((r for r in self.requests if r["id"] == request_id), None)

    def request_status(self, req, pupil_id, adult_id, venue, t=None, include_limits=True, by_receipt=True):
        """判断一次指定是否形成有效许可。

        状态码用于值班核对；`valid` 为真才可凭该指定交接。
        """
        t = self.at if t is None else t
        reasons = []
        if req["pupil"] != pupil_id or req["adult"] != adult_id:
            reasons.append("not_for_this_pickup")
        if venue is not None and req["venue"] != venue:
            reasons.append("wrong_venue")
        if t < req["created_at"]:
            reasons.append("not_yet_valid")
        if req["limit_at"] and t >= req["limit_at"]:
            reasons.append("expired")
        guardian = req["guardian"]
        if not self.is_guardian(guardian, pupil_id, at=req["created_at"]):
            reasons.append("guardian_not_authorized")
        if not self.active_adult(adult_id):
            reasons.append("adult_inactive")
        withdrawal = next((w for w in self.withdrawals if w["request"] == req["id"] and w["at"] <= t), None)
        if withdrawal:
            reasons.append("withdrawn")
        if include_limits:
            if self.restricted(pupil_id, adult_id, t, by_receipt):
                reasons.append("restricted_target")
        if reasons:
            return {"decision": "invalid", "request": req["id"], "reasons": reasons}
        return {"decision": "valid", "request": req["id"], "reasons": []}

    def valid_designations(self, pupil_id, adult_id, venue=None, t=None, by_receipt=True):
        found = []
        for req in self.requests:
            status = self.request_status(req, pupil_id, adult_id, venue, t, by_receipt=by_receipt)
            if status["decision"] == "valid":
                found.append(req)
        return found


    # ---- 重放 -------------------------------------------------------
    def replay(self):
        """按发生时间重放已知事实，得到实际保管方与已发生的交回。"""
        pupil_ids = set(self.pupils)
        state = {}
        for pid in pupil_ids:
            row = self.pupils[pid]
            state[pid] = {
                "custody": {"mode": "desk", "venue": row["choice"]} if row["choice"] else {"mode": "unknown"},
                "transfer": None,
                "release": None,
                "release_facts": [],
                "conflicts": [],
                "events": [],
            }

        def append_conflict(pid, message, obs_id=None):
            if pid in state:
                state[pid]["conflicts"].append({"message": message, "observation": obs_id or ""})

        ordered = sorted(
            (
                o for o in self.observations
                if _time(o["observed_at"], 0) <= self.at
            ),
            key=lambda o: (o["observed_at"], o["received_at"], o["id"]),
        )
        for o in ordered:
            pid = o["pupil"]
            if pid not in state:
                continue
            s = state[pid]
            kind = o["kind"]
            s["events"].append(o["id"])
            if kind == "transfer_started":
                if s["release"] or s["transfer"]:
                    append_conflict(pid, "移交起始落在已交回或另一段移交之后", o["id"])
                    continue
                s["transfer"] = {
                    "id": o["id"],
                    "from": o["venue"],
                    "to": None,
                    "observed_at": o["observed_at"],
                    "received_at": o["received_at"],
                }
                s["custody"] = {"mode": "transfer", "from": o["venue"], "to": None}
            elif kind == "transfer_received":
                if not s["transfer"]:
                    append_conflict(pid, "接收记录没有对应的转出起点", o["id"])
                    continue
                if s["release"]:
                    append_conflict(pid, "接收记录晚于已发生的交回，不移交保管责任", o["id"])
                    continue
                s["transfer"]["to"] = o["venue"]
                s["transfer"]["received_observed_at"] = o["observed_at"]
                s["custody"] = {"mode": "desk", "venue": o["venue"]}
                s["transfer"] = None
            elif kind == "transfer_returned":
                if not s["transfer"]:
                    append_conflict(pid, "返回原柜台的记录没有对应的进行中移交", o["id"])
                    continue
                s["custody"] = {"mode": "desk", "venue": o["venue"]}
                s["transfer"] = None
            elif kind in ("physically_released", "desk_release"):
                if s["release"]:
                    append_conflict(pid, "同一学员出现第二笔交回事实；只保留最早实际发生的一笔", o["id"])
                    s["release_facts"].append(
                        {"observation": o, "duplicate": True, "custody_before": None}
                    )
                    continue
                custody_before = dict(s["custody"])
                transfer_before = s["transfer"]["id"] if s["transfer"] else None
                s["release"] = {
                    "observation": o,
                    "pupil": pid,
                    "observed_at": o["observed_at"],
                    "received_at": o["received_at"],
                    "adult": o["adult"],
                    "venue": o["venue"],
                    "kind": kind,
                    "related": o["related"],
                    "custody_before": custody_before,
                    "transfer_before": transfer_before,
                }
                s["release_facts"].append(
                    {"observation": o, "duplicate": False, "custody_before": custody_before}
                )
                s["custody"] = {
                    "mode": "released",
                    "adult": o["adult"],
                    "venue": o["venue"],
                    "observed_at": o["observed_at"],
                }
                s["transfer"] = None
        return state

    def custody_of(self, pupil_id, state=None):
        s = (state or self.replay()).get(pupil_id)
        return s["custody"] if s else {"mode": "unknown"}

    # ---- 交回是否合规 -----------------------------------------------
    def assess_release(self, fact, custody_before, transfer_before, obs=None):
        """按交回发生时的有效事实核对身份、接领权与保管方。"""
        t = fact["observed_at"]
        violations = []
        notes = []

        if custody_before.get("mode") != "desk" or custody_before.get("venue") != fact["venue"]:
            violations.append("wrong_custody")
        if transfer_before:
            violations.append("transfer_was_active")

        adult = fact["adult"]
        if not adult:
            violations.append("no_identified_adult")
        else:
            if not self.active_adult(adult):
                violations.append("adult_inactive")
        verification = next(
            (v for v in self.verifications if v["adult"] == adult and v["at"] <= t), None
        )
        if verification is None:
            violations.append("identity_not_verified")

        # 以事发时已经生效的限制与冻结为准，不看回执何时送达。
        if self.restricted(fact["pupil"], adult, t, by_receipt=False):
            violations.append("restricted_target")
            notes.append("限制在交回之前已经生效")
        # 冻结正在进行的范围通知会拦下对外交回；已确认的限制单独计一项。
        if self.pending_affecting(fact["pupil"], t, by_receipt=False):
            violations.append("scope_pending")
            notes.append("交回发生在范围尚未核清的冻结期内")

        authority = None
        if adult and self.is_guardian(adult, fact["pupil"], at=t):
            authority = {"basis": "guardian", "record": next(
                (r["id"] for r in self.relationships_between(adult, fact["pupil"], t) if r["kind"] == "guardian"),
                "",
            )}
        elif adult:
            valid = self.valid_designations(
                fact["pupil"], adult, fact["venue"], t, by_receipt=False
            )
            valid = [r for r in valid if not self.restricted(fact["pupil"], adult, t, by_receipt=False)]
            if valid:
                authority = {"basis": "designation", "record": valid[0]["id"]}
            else:
                related = self.request(fact["related"]) if fact["related"] else None
                if related:
                    status = self.request_status(
                        related, fact["pupil"], adult, fact["venue"], t, by_receipt=False
                    )
                    notes.append("现场使用的指定未形成许可：" + ",".join(status["reasons"]))
        if authority is None:
            violations.append("no_valid_authority")

        return {
            "observation": fact["observation"]["id"],
            "observed_at": t,
            "received_at": fact["received_at"],
            "adult": adult,
            "venue": fact["venue"],
            "compliant": not violations,
            "violations": violations,
            "notes": notes,
            "identity": verification,
            "authority": authority,
        }

    # ---- 当前接领资格 -----------------------------------------------
    def claim(self, adult_id, pupil_id, venue=None):
        """接领人视角：是否有权、能否交接、下一步。"""
        pupil = self.pupil(pupil_id)
        result = {
            "pupil": pupil_id,
            "adult": adult_id,
            "verified": self.verification(adult_id) is not None,
            "entitlement": "none",
            "pickup_allowed": False,
            "blockers": [],
            "next_step": "",
        }
        if pupil is None:
            result["blockers"].append("unknown_pupil")
            result["next_step"] = "请核对学员编号；服务台不能据姓名或回执查找学员"
            return result

        if not self.active_adult(adult_id):
            result["blockers"].append("unknown_or_inactive_adult")
            result["next_step"] = "请使用登记处核发的成年身份编号"
            return result
        if not result["verified"]:
            result["blockers"].append("identity_not_verified")
            result["next_step"] = "请先到登记处核验本人身份；仅使用合成编号，不收集真实证件"
            return result

        state = self.replay()[pupil_id]
        guardianship = self.is_guardian(adult_id, pupil_id)
        contact = self.relationship_kind(adult_id, pupil_id) == "contact"
        designation = self.valid_designations(pupil_id, adult_id, venue)
        other_venue = [
            r for r in self.valid_designations(pupil_id, adult_id)
            if venue is not None and r["venue"] != venue
        ]
        if contact and not guardianship and not designation:
            result["entitlement"] = "notification"
            result["pickup_allowed"] = False
        elif guardianship:
            result["entitlement"] = "guardian"
        elif designation:
            result["entitlement"] = "designation"
            result["designation"] = designation[0]["id"]

        if state["release"]:
            release = state["release"]
            result["pickup_allowed"] = False
            result["released"] = True
            result["released_adult"] = release["adult"]
            result["blockers"].append("already_released")
            result["next_step"] = "该学员已完成交回，不能再次交回"
            return result
        if state["transfer"]:
            result["pickup_allowed"] = False
            result["blockers"].append("transfer_in_progress")
            result["next_step"] = "跨馆移交尚未确认，两个柜台都不能交回；请等待接收柜台确认或由原柜台继续保管"
            return result

        restrictions = self.restrictions_for(pupil_id, adult_id)
        pending = self.pending_affecting(pupil_id)
        if restrictions:
            result["pickup_allowed"] = False
            result["blockers"].append("restricted_target")
            result["restrictions"] = [r["id"] for r in restrictions]
            result["next_step"] = "当前接领限制禁止向该成年人或该学员交接"
        if pending:
            result["pickup_allowed"] = False
            result["blockers"].append("scope_pending")
            result["pending"] = [p["id"] for p in pending]
            result["next_step"] = "限制范围核对中，对尚未核清的学员暂不交回；请等待登记处核清范围"

        holder = state["custody"]
        can_pickup = guardianship or bool(designation)
        if can_pickup:
            if restrictions or pending:
                can_pickup = False
            elif holder.get("mode") == "desk":
                if venue is not None and holder.get("venue") != venue:
                    can_pickup = False
                    result["blockers"].append("wrong_venue")
                    result["next_step"] = "当前保管柜台是 %s；请前往该柜台办理" % holder["venue"]
                else:
                    result["entitlement"] = "guardian" if guardianship else "designation"
                    if designation:
                        result["designation"] = designation[0]["id"]
                    result["next_step"] = "可以办理：请出示本人身份核验，并经柜台核对当前保管方"
            else:
                can_pickup = False
                result["blockers"].append("custody_unknown")
                result["next_step"] = "当前实际保管方尚未核对，请由服务主管协调"
        elif other_venue and not restrictions and not pending:
            result["blockers"].append("wrong_venue")
            result["designation"] = other_venue[0]["id"]
            result["next_step"] = "指定用于 %s；请前往该场馆办理" % other_venue[0]["venue"]
        elif other_venue:
            result["blockers"].append("wrong_venue")
            result["next_step"] = "该指定不适用于本场馆；请先按登记处说明核对"

        if result["entitlement"] == "notification" and not can_pickup:
            result["blockers"].append("notification_only")
            result["next_step"] = "报名联系人只负责接收通知，无接领权限；请联系监护人核验后指定接领人"
        elif not can_pickup and not result["blockers"]:
            result["blockers"].append("no_pickup_authority")
            result["next_step"] = "请由监护人本人核验后前来，或由监护人核验后指定一名成年人"

        result["pickup_allowed"] = can_pickup
        return result
