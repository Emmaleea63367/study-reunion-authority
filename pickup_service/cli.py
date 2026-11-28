"""命令行：让登记员、两端服务台、接领人与服务主管实际办理。"""
import argparse
import json
import sys

from .errors import Refused, NotAuthorized
from .service import Actor, Service
from .store import Store

ROLES = ["registrar", "desk", "guardian", "delegate", "contact", "guide", "supervisor"]


def build_parser():
    parser = argparse.ArgumentParser(description="接领服务台：按角色办理合成资料的接领、移交与限制核对")
    parser.add_argument("--state", help="演练状态文件；缺省使用内存状态")
    parser.add_argument("--now", type=int, help="演练当前分钟数；缺省取本机时间")
    sub = parser.add_subparsers(dest="command")

    def add(name, help_text):
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--actor", required=True, help="办理人编号（成人编号或来源编号）")
        p.add_argument("--role", required=True, choices=ROLES)
        p.add_argument("--venue", default="", choices=["", "east", "west"], help="值班人员所在柜台")
        return p

    p = add("verify", "登记处或柜台核验成年身份")
    p.add_argument("adult")

    p = add("designate", "监护人核验后登记一次接领指定")
    p.add_argument("pupil")
    p.add_argument("designated_adult")
    p.add_argument("venue", choices=["east", "west"])
    p.add_argument("--guardian", required=True, help="已核验的监护人编号")
    p.add_argument("--limit-at", type=int, help="指定到期分钟数")

    p = add("withdraw", "撤回一条指定")
    p.add_argument("request")

    p = add("limit", "登记限制或范围通知")
    p.add_argument("kind", choices=["limited_pending", "limited_confirmed", "outside_pending_scope"])
    p.add_argument("--pupil", default="")
    p.add_argument("--adult", default="")
    p.add_argument("--related", default="")
    p.add_argument("--observed-at", type=int, help="通知实际发生的分钟数")

    p = add("status", "核查学员当前保管责任")
    p.add_argument("pupil")

    p = add("check-pickup", "值班人员核对某成年人能否接领")
    p.add_argument("pupil")
    p.add_argument("adult")
    p.add_argument("--at-venue", choices=["east", "west"])

    p = add("release", "从本柜台完成一次交回")
    p.add_argument("pupil")
    p.add_argument("adult")
    p.add_argument("--request", default="", help="本次接领所依据的指定编号")

    p = add("start-transfer", "转出柜台发起跨馆移交")
    p.add_argument("pupil")
    p.add_argument("to", choices=["east", "west"])

    p = add("receive-transfer", "接收柜台确认实际接到")
    p.add_argument("pupil")
    p.add_argument("from_venue", choices=["east", "west"])
    p.add_argument("--related", default="")

    p = add("return-custody", "双方明确改由原柜台继续保管")
    p.add_argument("pupil")
    p.add_argument("from_venue", choices=["east", "west"])
    p.add_argument("--related", default="")

    p = add("report-release", "带队记录报告现场已完成的交回")
    p.add_argument("pupil")
    p.add_argument("adult")
    p.add_argument("--request", default="")
    p.add_argument("--observed-at", type=int, help="现场交回实际发生的分钟数")

    p = add("my-pickup", "接领人查询自己的接领状态与下一步")
    p.add_argument("pupil")
    p.add_argument("--at-venue", choices=["east", "west"])

    p = add("trace", "服务主管追溯责任")
    p.add_argument("pupil")
    p.add_argument("--at-venue", choices=["east", "west"])

    p = add("submit-release", "提交限制生效后已完成交回的可信事实")
    p.add_argument("pupil")
    p.add_argument("adult")
    p.add_argument("venue", choices=["east", "west"])
    p.add_argument("--request", default="")
    p.add_argument("--observed-at", type=int, help="交回实际发生的分钟数")

    p = add("late-receipt", "服务主管核对晚到回执")
    p.add_argument("pupil")
    p.add_argument("observation")

    p = add("resolve-scope", "服务主管核清冻结范围")
    p.add_argument("pupil")
    p.add_argument("--pending", default="")
    p.add_argument("--affected", choices=["yes", "no"])

    sub.add_parser("state", help="列出当前演练状态")
    return parser


def dispatch(service, args):
    actor = Actor(args.role, args.actor, args.venue)
    if args.command == "verify":
        if args.role == "registrar":
            return service.registrar_verify(actor, args.adult)
        return service.desk_verify(actor, args.adult)
    if args.command == "designate":
        return service.registrar_designate(
            actor, args.guardian, args.pupil, args.designated_adult, args.venue, args.limit_at
        )
    if args.command == "withdraw":
        return service.registrar_withdraw(actor, args.request)
    if args.command == "limit":
        return service.registrar_limit(
            actor, args.kind, args.pupil, args.adult, related=args.related,
            observed_at=args.observed_at,
        )
    if args.command == "status":
        return service.desk_status(actor, args.pupil, args.venue)
    if args.command == "check-pickup":
        return service.desk_check_pickup(actor, args.pupil, args.adult, args.at_venue)
    if args.command == "release":
        return service.desk_release(actor, args.pupil, args.adult, args.request or None)
    if args.command == "start-transfer":
        return service.desk_start_transfer(actor, args.pupil, args.to)
    if args.command == "receive-transfer":
        return service.desk_receive_transfer(actor, args.pupil, args.from_venue, args.related)
    if args.command == "return-custody":
        return service.desk_return_custody(actor, args.pupil, args.from_venue, args.related)
    if args.command == "report-release":
        return service.guide_report_release(
            actor, args.pupil, args.adult, args.request, reported_at=args.observed_at
        )
    if args.command == "my-pickup":
        return service.picker_status(actor, args.pupil, args.at_venue)
    if args.command == "trace":
        return service.supervisor_trace(actor, args.pupil, args.at_venue)
    if args.command == "submit-release":
        return service.supervisor_submit_release(
            actor, args.pupil, args.adult, args.venue, args.request,
            observed_at=args.observed_at,
        )
    if args.command == "late-receipt":
        return service.supervisor_confirm_late_receipt(actor, args.pupil, args.observation)
    if args.command == "resolve-scope":
        affected = None if args.affected is None else args.affected == "yes"
        return service.supervisor_resolve_scope(actor, args.pupil, args.pending, affected)
    raise SystemExit("unknown command")


def export_state(store):
    return {
        "verifications": store.verifications,
        "withdrawals": store.withdrawals,
        "requests": store.requests,
        "observations": store.observations,
        "actions": store.actions,
        "tickets": store.tickets,
        "decisions": store.decisions,
    }


def main(argv=None, clock=None):
    args = build_parser().parse_args(argv)
    if args.command is None:
        build_parser().print_help()
        return 0
    if args.now is not None:
        if clock is not None:
            raise SystemExit("--now 与注入时钟不能同时使用")
        clock = lambda: args.now
    store = Store(state_path=args.state, clock=clock)
    service = Service(store)
    if args.command == "state":
        print(json.dumps(export_state(store), ensure_ascii=False, indent=2))
        return 0
    try:
        result = dispatch(service, args)
    except (Refused, NotAuthorized) as exc:
        print(json.dumps(exc.to_dict(), ensure_ascii=False, indent=2))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
