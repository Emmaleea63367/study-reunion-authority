"""各角色实际办理的操作。

一次办理成功时，除了返回给调用方的视图，还会写入一条审计记录：谁以什么
身份、依据哪条资料或事实、在哪个时间点做了哪一步，以及因此拦下了谁。
"""
from dataclasses import dataclass

from .errors import NotAuthorized, Refused

VENUES = ("east", "west")
SOURCE_BY_ROLE = {"east": "east-desk", "west": "west-desk"}


@dataclass
class Actor:
    role: str
    identity: str
    venue: str = ""

    @property
    def source(self):
        return SOURCE_BY_ROLE.get(self.venue, self.role)


class Service:
    def __init__(self, store):
        self.store = store

    # ---- 通用 -------------------------------------------------------
    def _ctx(self, at=None):
        return self.store.context(self.store.now() if at is None else at)

    def _require_adult(self, adult_id):
        row = self.store.base("adults").get(adult_id)
        if not row or row["status"] != "active":
            raise Refused("unknown_or_inactive_adult", "成年身份未登记或已停用", adult=adult_id)
        return row

    def _require_pupil(self, pupil_id):
        row = self.store.base("pupils").get(pupil_id)
        if not row:
            raise Refused("unknown_pupil", "学员编号未登记", pupil=pupil_id)
        return row

    def _require_venue(self, venue):
        if venue not in VENUES:
            raise Refused("unknown_venue", "场馆编号未知", venue=venue)

    def _audit(self, actor, action, pupil, outcome, **detail):
        row = {
            "id": self.store._next("Z", self.store.decisions),
            "actor": actor.identity,
            "role": actor.role,
            "venue": actor.venue,
            "action": action,
            "pupil": pupil,
            "at": self.store.now(),
            "outcome": outcome,
        }
        row.update(detail)
        self.store.decisions.append(row)
        self.store.save()
        return row

    # ---- 登记处 -----------------------------------------------------
    def registrar_verify(self, actor, adult_id):
        if actor.role != "registrar":
            raise NotAuthorized("只有登记处可以返回已核验身份", actor=actor.identity)
        self._require_adult(adult_id)
        row = self.store.new_verification(adult_id, self.store.now())
        self._audit(actor, "registrar_verify", "", "verified", adult=adult_id, verification=row["id"])
        return {"outcome": "ok", "verification": row}

    def registrar_designate(self, actor, guardian_id, pupil_id, adult_id, venue, limit_at=None):
        """监护人本人核验后，由登记处登记只用于某学员、当天行程和指定一次的接领。"""
        if actor.role != "registrar":
            raise NotAuthorized("只有登记处可以登记指定", actor=actor.identity)
        self._require_pupil(pupil_id)
        self._require_adult(guardian_id)
        self._require_adult(adult_id)
        self._require_venue(venue)
        at = self.store.now()
        ctx = self._ctx(at)
        if ctx.restricted(pupil_id, adult_id):
            raise Refused(
                "restricted_target", "限制禁止面向该成年人或该学员指定",
                pupil=pupil_id, adult=adult_id,
            )
        if not ctx.verification(guardian_id):
            raise Refused("guardian_not_verified", "监护人本人尚未核验", guardian=guardian_id)
        if not ctx.is_guardian(guardian_id, pupil_id):
            raise Refused("guardian_not_authorized", "该成年人不是该学员的监护人", guardian=guardian_id)
        stored = self.store.new_request(pupil_id, guardian_id, adult_id, venue, at, limit_at or "")
        ctx = self._ctx(at)
        status = ctx.request_status(stored, pupil_id, adult_id, venue, at)
        if status["decision"] != "valid":
            self.store.requests.remove(stored)
            self.store.save()
            raise Refused(
                "invalid_designation", "该指定没有形成有效许可",
                pupil=pupil_id, adult=adult_id, request=stored["id"], reasons=status["reasons"],
            )
        self._audit(
            actor, "registrar_designate", pupil_id, "designated",
            request=stored["id"], adult=adult_id, venue=venue,
        )
        return {"outcome": "ok", "request": stored, "check": status}

    def registrar_withdraw(self, actor, request_id):
        if actor.role != "registrar":
            raise NotAuthorized("只有登记处可以撤回指定", actor=actor.identity)
        req = next((r for r in self.store.all_requests() if r["id"] == request_id), None)
        if not req:
            raise Refused("unknown_request", "指定编号未登记", request=request_id)
        at = self.store.now()
        ctx = self._ctx(at)
        released = ctx.replay()[req["pupil"]]["release"]
        if released and released["observed_at"] <= at:
            raise Refused(
                "already_released", "指定所指向的接领已经实际发生，撤回不能改变它",
                request=request_id, observation=released["observation"]["id"],
            )
        row = {"id": self.store._next("W", self.store.withdrawals), "request": request_id, "at": at}
        self.store.withdrawals.append(row)
        self._audit(actor, "registrar_withdraw", req["pupil"], "withdrawn", request=request_id, withdrawal=row["id"])
        return {"outcome": "ok", "withdrawal": row}

    def registrar_limit(self, actor, kind, pupil_id="", adult_id="", source="school", related="", observed_at=None):
        if actor.role != "registrar":
            raise NotAuthorized("只有登记处可以发布限制与范围通知", actor=actor.identity)
        if kind not in ("limited_pending", "limited_confirmed", "outside_pending_scope"):
            raise Refused("unknown_kind", "登记处不能发布这类事实", kind=kind)
        if pupil_id:
            self._require_pupil(pupil_id)
        if adult_id:
            self._require_adult(adult_id)
        if kind != "outside_pending_scope" and not pupil_id and not adult_id:
            raise Refused("empty_scope", "限制通知至少需要一个已知对象", kind=kind)
        if kind == "outside_pending_scope" and not pupil_id:
            raise Refused("empty_scope", "排除通知需要指明学员", kind=kind)
        at = self.store.now() if observed_at is None else observed_at
        if at > self.store.now():
            raise Refused("future_observation", "限制通知不能晚于当前时刻", observed_at=at)
        row = self.store.new_observation(
            source, at, kind, pupil_id, adult_id, "", related
        )
        self._audit(actor, "registrar_limit", pupil_id, "recorded", observation=row["id"], kind=kind)
        return {"outcome": "ok", "observation": row}

    # ---- 柜台共同 ---------------------------------------------------
    def _desk(self, actor, venue):
        self._require_venue(venue)
        if actor.role not in ("desk", "supervisor"):
            raise NotAuthorized("只有柜台值班人员或服务主管可以核对保管责任", actor=actor.identity)
        if actor.role == "desk" and actor.venue != venue:
            raise NotAuthorized("值班人员只能在自己的柜台办理", actor=actor.identity)
        return self._ctx()

    def desk_check_pickup(self, actor, pupil_id, adult_id, venue=None):
        """值班人员在放人前确认这名成年人是否有权接领，以及下一步。"""
        self._require_pupil(pupil_id)
        self._require_adult(adult_id)
        venue = venue or actor.venue
        ctx = self._desk(actor, venue)
        claim = ctx.claim(adult_id, pupil_id, venue)
        claim["checked_by"] = actor.identity
        claim["checked_at"] = ctx.at
        claim["venue"] = venue
        return claim

    def desk_status(self, actor, pupil_id, venue):
        self._require_pupil(pupil_id)
        ctx = self._desk(actor, venue)
        state = ctx.replay()[pupil_id]
        return {
            "outcome": "ok",
            "pupil": pupil_id,
            "venue": venue,
            "custody": state["custody"],
            "transfer": state["transfer"],
            "release": state["release"],
            "pending": [p["id"] for p in ctx.pending_affecting(pupil_id)],
        }

    def desk_verify(self, actor, adult_id):
        """柜台以本人身份核验；核验记录进入服务台，供两个柜台核对。"""
        if actor.role == "desk" and not actor.venue:
            raise NotAuthorized("柜台值班人员需要指定所属柜台", actor=actor.identity)
        if actor.role not in ("desk", "registrar"):
            raise NotAuthorized("身份核验由登记处或柜台以本人身份办理", actor=actor.identity)
        self._require_adult(adult_id)
        ctx = self._ctx()
        record = ctx.verification(adult_id)
        if not record:
            record = self.store.new_verification(adult_id, self.store.now())
        self._audit(actor, "desk_verify", "", "verified", adult=adult_id, verification=record["id"])
        return {"outcome": "ok", "adult": adult_id, "verification": record, "by": actor.identity}

    def _check_handover(self, ctx, pupil_id, adult_id, venue):
        """核实当前保管方、身份与接领权；返回可写入审计的核对摘要。"""
        state = ctx.replay()[pupil_id]
        if state["release"]:
            raise Refused("already_released", "该学员已经完成交回，不能再交回",
                          pupil=pupil_id, observation=state["release"]["observation"]["id"])
        if state["transfer"]:
            raise Refused("transfer_in_progress", "跨馆移交尚未确认，两个柜台都不能向成年人交回",
                          pupil=pupil_id, transfer=state["transfer"]["id"])
        custody = state["custody"]
        if custody.get("mode") != "desk" or custody.get("venue") != venue:
            raise Refused("wrong_custody", "当前保管方不是本柜台，不能由本柜台交回",
                          pupil=pupil_id, custody=custody)
        if not ctx.verification(adult_id):
            raise Refused("identity_not_verified", "接领人尚未以本人身份核验", adult=adult_id)
        if not ctx.active_adult(adult_id):
            raise Refused("adult_inactive", "该成年人身份已停用", adult=adult_id)
        restrictions = ctx.restrictions_for(pupil_id, adult_id)
        if restrictions:
            raise Refused("restricted_target", "限制禁止面向该成年人或该学员交接",
                          pupil=pupil_id, adult=adult_id, restrictions=[r["id"] for r in restrictions])
        pending = ctx.pending_affecting(pupil_id)
        if pending:
            raise Refused("scope_pending", "限制范围尚未核清，该学员暂不办理对外交回",
                          pupil=pupil_id, pending=[p["id"] for p in pending])
        return {
            "custody": custody,
            "identity": ctx.verification(adult_id),
            "restrictions": [],
            "pending": [],
        }

    def _authority(self, ctx, pupil_id, adult_id, venue, request_id):
        if ctx.is_guardian(adult_id, pupil_id):
            record = next(r["id"] for r in ctx.relationships_between(adult_id, pupil_id) if r["kind"] == "guardian")
            return {"basis": "guardian", "record": record}
        if not request_id:
            raise Refused("no_valid_authority",
                          "既非监护人本人，也没有针对本次行程与这次接领的有效指定",
                          pupil=pupil_id, adult=adult_id)
        req = next((r for r in ctx.requests if r["id"] == request_id), None)
        if not req:
            raise Refused("unknown_request", "指定编号未登记", request=request_id, pupil=pupil_id)
        status = ctx.request_status(req, pupil_id, adult_id, venue)
        if status["decision"] != "valid":
            raise Refused("invalid_designation", "该指定没有形成有效许可",
                          pupil=pupil_id, adult=adult_id, request=request_id, reasons=status["reasons"])
        return {"basis": "designation", "request": request_id}

    def desk_release(self, actor, pupil_id, adult_id, request_id=None):
        self._require_pupil(pupil_id)
        if not actor.venue:
            raise NotAuthorized("柜台值班人员需要指定所属柜台", actor=actor.identity)
        ctx = self._desk(actor, actor.venue)
        summary = self._check_handover(ctx, pupil_id, adult_id, actor.venue)
        basis = self._authority(ctx, pupil_id, adult_id, actor.venue, request_id)

        observation = self.store.new_observation(
            actor.source, self.store.now(), "desk_release", pupil_id, adult_id,
            actor.venue, request_id or "",
        )
        action = {
            "id": self.store._next("K", self.store.actions),
            "pupil": pupil_id,
            "venue": actor.venue,
            "adult": adult_id,
            "by": actor.identity,
            "role": actor.role,
            "at": observation["observed_at"],
            "status": "returned",
            "basis": basis,
            "identity": summary["identity"],
            "custody_before": summary["custody"],
            "observation": observation["id"],
        }
        self.store.actions.append(action)
        self._audit(
            actor, "desk_release", pupil_id, "released",
            adult=adult_id, basis=basis, identity=summary["identity"],
            custody=summary["custody"], observation=observation["id"],
        )
        return {"outcome": "ok", "pupil": pupil_id, "adult": adult_id, "basis": basis,
                "action": action, "observation": observation}

    def desk_start_transfer(self, actor, pupil_id, to_venue):
        self._require_pupil(pupil_id)
        if not actor.venue:
            raise NotAuthorized("柜台值班人员需要指定所属柜台", actor=actor.identity)
        self._require_venue(to_venue)
        if actor.venue == to_venue:
            raise Refused("same_venue", "转出与接收不能是同一柜台", venue=actor.venue)
        ctx = self._desk(actor, actor.venue)
        state = ctx.replay()[pupil_id]
        if state["release"]:
            raise Refused("already_released", "该学员已完成交回，不能再移交",
                          pupil=pupil_id, observation=state["release"]["observation"]["id"])
        if state["transfer"]:
            raise Refused("transfer_in_progress", "已有移交尚未确认", pupil=pupil_id,
                          transfer=state["transfer"]["id"])
        custody = state["custody"]
        if custody.get("mode") != "desk" or custody.get("venue") != actor.venue:
            raise Refused("wrong_custody", "当前保管方不是本柜台", pupil=pupil_id, custody=custody)
        observation = self.store.new_observation(
            actor.source, self.store.now(), "transfer_started", pupil_id, "", actor.venue, ""
        )
        self._audit(actor, "desk_start_transfer", pupil_id, "transferring",
                    from_venue=actor.venue, to=to_venue, observation=observation["id"])
        return {"outcome": "ok", "pupil": pupil_id, "from": actor.venue, "to": to_venue,
                "observation": observation}

    def desk_receive_transfer(self, actor, pupil_id, from_venue, related=""):
        self._require_pupil(pupil_id)
        if not actor.venue:
            raise NotAuthorized("柜台值班人员需要指定所属柜台", actor=actor.identity)
        self._require_venue(from_venue)
        if actor.venue == from_venue:
            raise Refused("same_venue", "接收方必须是另一个柜台", venue=actor.venue)
        ctx = self._desk(actor, actor.venue)
        witness = {"by": actor.identity, "role": actor.role, "venue": actor.venue}
        state = ctx.replay()[pupil_id]
        if state["release"]:
            raise Refused("already_released", "该学员已完成交回，移交不能改变它",
                          pupil=pupil_id, observation=state["release"]["observation"]["id"])
        transfer = state["transfer"]
        if not transfer or transfer["from"] != from_venue:
            raise Refused("no_active_transfer", "没有由该柜台发起的进行中移交",
                          pupil=pupil_id, transfer=transfer)
        observation = self.store.new_observation(
            actor.source, self.store.now(), "transfer_received", pupil_id, "",
            actor.venue, related or transfer["id"],
        )
        action = {
            "id": self.store._next("K", self.store.actions),
            "pupil": pupil_id,
            "venue": actor.venue,
            "adult": "",
            "by": actor.identity,
            "role": actor.role,
            "at": observation["observed_at"],
            "status": "received",
            "transfer": transfer["id"],
            "witness": witness,
            "observation": observation["id"],
        }
        self.store.actions.append(action)
        self._audit(actor, "desk_receive_transfer", pupil_id, "received",
                    from_venue=from_venue, transfer=transfer["id"],
                    witness=witness, observation=observation["id"])
        return {"outcome": "ok", "pupil": pupil_id, "received_by": actor.venue,
                "action": action, "observation": observation}

    def desk_return_custody(self, actor, pupil_id, from_venue, related=""):
        """双方明确改由原柜台继续保管。"""
        self._require_pupil(pupil_id)
        if not actor.venue:
            raise NotAuthorized("柜台值班人员需要指定所属柜台", actor=actor.identity)
        self._require_venue(from_venue)
        ctx = self._desk(actor, actor.venue)
        state = ctx.replay()[pupil_id]
        if state["release"]:
            raise Refused("already_released", "该学员已完成交回，移交不能改变它",
                          pupil=pupil_id, observation=state["release"]["observation"]["id"])
        transfer = state["transfer"]
        if not transfer or transfer["from"] != from_venue:
            raise Refused("no_active_transfer", "没有可改由原柜台保管的进行中移交",
                          pupil=pupil_id, transfer=transfer)
        observation = self.store.new_observation(
            actor.source, self.store.now(), "transfer_returned", pupil_id, "", from_venue,
            related or transfer["id"],
        )
        self._audit(actor, "desk_return_custody", pupil_id, "returned_to_origin",
                    custody_venue=from_venue, observation=observation["id"])
        return {"outcome": "ok", "pupil": pupil_id, "custody": from_venue, "observation": observation}

    def guide_report_release(self, actor, pupil_id, adult_id, request_id="", venue="", reported_at=None):
        """可信的带队记录报告现场已完成的交回。

        现场事实按发生时间生效；回执何时被服务台收到，不改变已经发生的交回。
        """
        if actor.role != "guide":
            raise NotAuthorized("只有可信的带队记录可以报告现场已完成的交回", actor=actor.identity)
        self._require_pupil(pupil_id)
        self._require_adult(adult_id)
        venue = venue or actor.venue
        self._require_venue(venue)
        at = self.store.now() if reported_at is None else reported_at
        if at > self.store.now():
            raise Refused("future_observation", "现场交回不能晚于当前时刻", observed_at=at)
        ctx = self._ctx()
        if ctx.replay()[pupil_id]["release"]:
            raise Refused("already_released", "该学员已经发生交回，不能再次交回",
                          pupil=pupil_id, observation=ctx.replay()[pupil_id]["release"]["observation"]["id"])
        observation = self.store.new_observation(
            "guide", at, "physically_released", pupil_id, adult_id,
            venue, request_id,
        )
        self._audit(actor, "guide_report_release", pupil_id, "reported",
                    adult=adult_id, venue=venue, observation=observation["id"])
        return {"outcome": "ok", "pupil": pupil_id, "observation": observation}

    # ---- 接领人 -----------------------------------------------------
    def picker_status(self, actor, pupil_id, venue=None):
        if actor.role not in ("guardian", "delegate", "contact"):
            raise NotAuthorized("只有接领相关成年人可以查询接领状态", actor=actor.identity)
        self._require_pupil(pupil_id)
        ctx = self._ctx()
        if actor.role == "delegate":
            named = any(r["pupil"] == pupil_id and r["adult"] == actor.identity for r in ctx.requests)
            if not named:
                raise NotAuthorized("受指定人只能查询自己获授的接领", actor=actor.identity)
        elif actor.role == "contact":
            known = ctx.relationship_kind(actor.identity, pupil_id) == "contact"
            designated = ctx.valid_designations(pupil_id, actor.identity)
            if not known and not designated:
                raise NotAuthorized("联系人只能查询自己负责接收的通知", actor=actor.identity)
        elif actor.role == "guardian":
            if not ctx.is_guardian(actor.identity, pupil_id):
                raise NotAuthorized("监护人只能查询自己监护的学员", actor=actor.identity)
        claim = ctx.claim(actor.identity, pupil_id, venue)
        if actor.role == "delegate" and not claim.get("verified", False):
            # 受指定人只看到是否已核验，不因未核验而暴露接领对象的其他状态。
            return {
                "pupil": pupil_id,
                "adult": actor.identity,
                "verified": False,
                "entitlement": "designation",
                "pickup_allowed": False,
                "blockers": ["identity_not_verified"],
                "next_step": "请先以本人身份核验；核验后再查询接领状态",
            }
        return claim

    # ---- 服务主管 ---------------------------------------------------
    def supervisor_trace(self, actor, pupil_id, venue=None):
        """哪条身份证明、接领决定和现场事实各自对结果起了什么作用，及当前需由哪一方处理。"""
        if actor.role != "supervisor":
            raise NotAuthorized("只有服务主管可以进行责任追溯", actor=actor.identity)
        self._require_pupil(pupil_id)
        if venue:
            self._require_venue(venue)
        ctx = self._ctx()
        state = ctx.replay()[pupil_id]
        release = state["release"]

        identity = None
        authority = None
        release_check = None
        if release:
            identity = next(
                (v for v in ctx.verifications
                 if v["adult"] == release["adult"] and v["at"] <= release["observed_at"]), None
            )
            adult = release["adult"]
            if ctx.is_guardian(adult, pupil_id, at=release["observed_at"]):
                authority = {"basis": "guardian"}
            else:
                valid = [
                    r for r in ctx.valid_designations(
                        pupil_id, adult, release["venue"], release["observed_at"], by_receipt=False
                    )
                    if r["id"] == release["related"] or not release["related"]
                ]
                if valid:
                    authority = {"basis": "designation", "request": valid[0]["id"]}
            release_check = ctx.assess_release(release, release["custody_before"], release["transfer_before"])

        custody = state["custody"]
        if release:
            if release_check["compliant"]:
                owner, handling = ("none", "已按合规交回留档，无需再放人")
            else:
                owner = "supervisor"
                handling = "交回事实保留，不得重新记为待接领，也不得当成合规；由服务主管处理"
        elif state["transfer"]:
            owner = {"east": "west", "west": "east"}.get(state["transfer"]["from"], "supervisor")
            handling = "等待接收柜台确认实际接到，或双方明确由原柜台继续保管"
        elif custody.get("mode") == "desk":
            owner = custody.get("venue")
            handling = "由当前保管柜台继续核对身份、接领权与保管方"
        else:
            owner, handling = ("supervisor", "实际保管方不明，先由服务主管核清")

        return {
            "pupil": pupil_id,
            "venue": venue,
            "identity_record": identity,
            "authority_record": authority,
            "field_facts": [
                {"observation": o["id"], "source": o["source"], "kind": o["kind"],
                 "observed_at": o["observed_at"], "received_at": o["received_at"],
                 "adult": o["adult"], "venue": o["venue"], "related": o["related"]}
                for o in ctx.observations if o["pupil"] == pupil_id
            ],
            "release_check": release_check,
            "decisions": [d for d in self.store.decisions if d.get("pupil") == pupil_id],
            "next_handler": owner,
            "handling": handling,
        }

    def supervisor_confirm_late_receipt(self, actor, pupil_id, observation_id):
        """承认一笔晚到回执不能推翻已经发生的交回。"""
        if actor.role != "supervisor":
            raise NotAuthorized("只有服务主管可以处理晚到回执", actor=actor.identity)
        self._require_pupil(pupil_id)
        ctx = self._ctx()
        state = ctx.replay()[pupil_id]
        if not state["release"]:
            raise Refused("nothing_released", "该学员没有已发生的交回可核对", pupil=pupil_id)
        receipt = next((o for o in ctx.observations if o["id"] == observation_id), None)
        if not receipt:
            raise Refused("unknown_observation", "记录编号未登记", observation=observation_id)
        superseded = receipt["received_at"] > state["release"]["observed_at"]
        return {
            "outcome": "ok",
            "pupil": pupil_id,
            "release": state["release"],
            "receipt": receipt,
            "superseded": superseded,
            "handling": "晚到回执不改变已经发生的交回" if superseded else "回执不早于已记录的交回",
        }

    def supervisor_submit_release(self, actor, pupil_id, adult_id, venue, request_id="",
                                  observed_at=None):
        """窗口后来提交在限制生效后已经完成交回的可信事实。

        无论事实本身是否合规，都保留现场事实，不把学员重新记为待接领。
        若核对发现它对不上身份、接领权或保管方，则另开事件单转服务主管，
        而不是把这次交回当成合规。
        """
        if actor.role not in ("supervisor", "desk"):
            raise NotAuthorized("只有服务主管或柜台可以提交此类事实", actor=actor.identity)
        if actor.role == "desk" and actor.venue != venue:
            raise NotAuthorized("柜台只能提交本柜台的事实", actor=actor.identity)
        self._require_pupil(pupil_id)
        self._require_adult(adult_id)
        self._require_venue(venue)
        at = self.store.now() if observed_at is None else observed_at
        if at > self.store.now():
            raise Refused("future_observation", "交回事实不能晚于当前时刻", observed_at=at)
        ctx = self._ctx()
        if ctx.replay()[pupil_id]["release"]:
            raise Refused("already_released", "该学员已经发生交回，只保留最早一笔", pupil=pupil_id)

        prospective = {
            "id": "X-prospective",
            "source": actor.source,
            "observed_at": at,
            "received_at": at,
            "kind": "physically_released",
            "pupil": pupil_id,
            "adult": adult_id,
            "venue": venue,
            "related": request_id,
        }
        ctx.observations = list(ctx.observations) + [prospective]
        # 按事实发生时的有效身份、限制与保管方核对，而不是按提交时刻。
        ctx.at = at
        fact = ctx.replay()[pupil_id]["release"]
        check = ctx.assess_release(fact, fact["custody_before"], fact["transfer_before"])

        observation = self.store.new_observation(
            actor.source, at, "physically_released", pupil_id, adult_id,
            venue, request_id,
        )
        result = {
            "outcome": "recorded" if check["compliant"] else "incident",
            "pupil": pupil_id,
            "release_check": check,
        }
        if check["compliant"]:
            action = {
                "id": self.store._next("K", self.store.actions),
                "pupil": pupil_id,
                "venue": venue,
                "adult": adult_id,
                "by": actor.identity,
                "role": actor.role,
                "at": observation["observed_at"],
                "status": "returned",
                "basis": check["authority"],
                "identity": check["identity"],
                "custody_before": fact["custody_before"],
                "observation": observation["id"],
            }
            self.store.actions.append(action)
            self._audit(actor, "submit_release", pupil_id, "recorded",
                        adult=adult_id, venue=venue, observation=observation["id"])
            result["handling"] = "已保留实际交回；后续不再重复交回"
            result["action"] = action
        else:
            ticket = self.store.new_ticket(
                pupil_id,
                "late_reported_release",
                "交回已在限制生效后实际发生；保留事实，不重新记为待接领，也不记为合规",
                {"observation": observation["id"], "violations": check["violations"]},
            )
            self._audit(actor, "submit_release", pupil_id, "incident_ticket",
                        adult=adult_id, venue=venue, observation=observation["id"], ticket=ticket["id"])
            result["ticket"] = ticket
            result["handling"] = "不得重新记为待接领，也不得把这次交回当成合规；转服务主管处理"
        return result

    def supervisor_resolve_scope(self, actor, pupil_id, pending_id="", affected=None):
        """主管核清冻结范围，再由登记处登记确认或排除。"""
        if actor.role != "supervisor":
            raise NotAuthorized("只有服务主管可以核清范围", actor=actor.identity)
        self._require_pupil(pupil_id)
        ctx = self._ctx()
        pending = ctx.pending_at()
        if not pending:
            raise Refused("nothing_pending", "当前没有待核范围的冻结", pupil=pupil_id)
        target = next((p for p in pending if not pending_id or p["id"] == pending_id), None)
        if not target:
            raise Refused("unknown_pending", "没有与该学员相关的待核冻结",
                          pupil=pupil_id, pending=pending_id)
        if affected is None:
            affected = target["pupil"] == pupil_id
        kind = "limited_confirmed" if affected else "outside_pending_scope"
        observation = self.store.new_observation(
            "supervisor-report", self.store.now(), kind, pupil_id,
            target["adult"] if affected else "", "", target["id"],
        )
        self._audit(actor, "supervisor_resolve_scope", pupil_id,
                    "affected" if affected else "unaffected",
                    pending=target["id"], observation=observation["id"])
        return {
            "outcome": "ok",
            "pending": target["id"],
            "ruled": "affected" if affected else "unaffected",
            "observation": observation,
            "registry_action": "登记处据此登记确认或排除；核清未受影响的同组学员可继续办理",
        }
