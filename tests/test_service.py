"""在合成资料上演练各角色：登记处、两端柜台、接领人与服务主管。

每个用例都通过同一个 `Service` 办理，并核对结果、拦截原因和审计记录；
不接收也不保存任何真实证件或生物特征。
"""
import tempfile
import unittest
from pathlib import Path

from pickup_service.errors import NotAuthorized, Refused
from pickup_service.service import Actor, Service
from pickup_service.store import Store

REG = Actor("registrar", "REG")
SUP = Actor("supervisor", "A-5")


def make(now):
    store = Store(clock=lambda: now)
    return store, Service(store)


def verify(service, adult):
    return service.registrar_verify(REG, adult)


class PermissionTests(unittest.TestCase):
    def test_designation_requires_verified_guardian(self):
        store, service = make(520)
        with self.assertRaises(Refused) as caught:
            service.registrar_designate(REG, "A-1", "L-31", "A-2", "west")
        self.assertEqual(caught.exception.code, "guardian_not_verified")

        verify(service, "A-4")
        with self.assertRaises(Refused) as caught:
            service.registrar_designate(REG, "A-4", "L-31", "A-2", "west")
        self.assertEqual(caught.exception.code, "guardian_not_authorized")

    def test_contact_cannot_pick_up(self):
        store, service = make(500)
        verify(service, "A-3")
        claim = service.picker_status(Actor("contact", "A-3"), "L-31", "east")
        self.assertFalse(claim["pickup_allowed"])
        self.assertIn("notification_only", claim["blockers"])
        self.assertIn("联系人", claim["next_step"])

    def test_delegate_needs_own_verification(self):
        store, service = make(530)
        claim = service.picker_status(Actor("delegate", "A-2"), "L-31", "west")
        self.assertFalse(claim["pickup_allowed"])
        self.assertIn("identity_not_verified", claim["blockers"])

    def test_contact_cannot_query_an_unrelated_pupil(self):
        store, service = make(500)
        with self.assertRaises(NotAuthorized):
            service.picker_status(Actor("contact", "A-3"), "L-32", "east")

    def test_receipt_number_does_not_locate_a_pupil(self):
        store, service = make(500)
        with self.assertRaises(Refused) as caught:
            service.desk_status(Actor("desk", "west-desk", "west"), "P-21", "west")
        self.assertEqual(caught.exception.code, "unknown_pupil")

    def test_desk_only_acts_inside_own_venue(self):
        store, service = make(548)
        with self.assertRaises(NotAuthorized):
            service.desk_status(Actor("desk", "east-desk", "east"), "L-31", "west")
        verify(service, "A-2")
        with self.assertRaises(NotAuthorized):
            service.desk_release(Actor("guardian", "A-1"), "L-31", "A-2", "P-21")

    def test_supervisor_required_for_trace(self):
        store, service = make(560)
        with self.assertRaises(NotAuthorized):
            service.supervisor_trace(Actor("desk", "west-desk", "west"), "L-31")


class HandoverTests(unittest.TestCase):
    def test_transfer_blocks_both_desks_until_received(self):
        store, service = make(535)
        verify(service, "A-2")
        east = Actor("desk", "east-desk", "east")
        west = Actor("desk", "west-desk", "west")

        status = service.desk_status(east, "L-31", "east")
        self.assertEqual(status["custody"]["mode"], "transfer")

        for actor in (east, west):
            with self.assertRaises(Refused) as caught:
                service.desk_release(actor, "L-31", "A-2", "P-21")
            self.assertEqual(caught.exception.code, "transfer_in_progress")

        service.desk_receive_transfer(west, "L-31", "east")
        released = service.desk_release(west, "L-31", "A-2", "P-21")
        self.assertEqual(released["basis"]["basis"], "designation")
        with self.assertRaises(Refused) as caught:
            service.desk_release(west, "L-31", "A-2", "P-21")
        self.assertEqual(caught.exception.code, "already_released")

    def test_receiver_acts_in_its_own_name(self):
        store, service = make(535)
        east = Actor("desk", "east-desk", "east")
        west = Actor("desk", "west-desk", "west")
        service.desk_start_transfer(east, "L-32", "west")
        with self.assertRaises(Refused) as caught:
            service.desk_receive_transfer(east, "L-32", "east")
        self.assertEqual(caught.exception.code, "same_venue")
        received = service.desk_receive_transfer(west, "L-32", "east")
        self.assertEqual(received["received_by"], "west")
        self.assertEqual(received["action"]["witness"]["by"], "west-desk")

    def test_both_desks_can_agree_to_keep_original_custody(self):
        store, service = make(540)
        east = Actor("desk", "east-desk", "east")
        service.desk_start_transfer(east, "L-32", "west")
        service.desk_return_custody(Actor("desk", "west-desk", "west"), "L-32", "east")
        status = service.desk_status(east, "L-32", "east")
        self.assertEqual(status["custody"], {"mode": "desk", "venue": "east"})
        verify(service, "A-4")
        released = service.desk_release(east, "L-32", "A-4")
        self.assertEqual(released["basis"]["basis"], "guardian")

    def test_handover_happens_once(self):
        store, service = make(600)
        self.assertTrue(service.desk_status(Actor("desk", "west-desk", "west"), "L-31", "west")["release"])
        for actor in (Actor("desk", "west-desk", "west"), Actor("desk", "east-desk", "east")):
            with self.assertRaises(Refused) as caught:
                service.desk_release(actor, "L-31", "A-2", "P-21")
            self.assertEqual(caught.exception.code, "already_released")
        with self.assertRaises(Refused):
            service.guide_report_release(Actor("guide", "GUIDE"), "L-31", "A-2", "P-21", "west")

    def test_wrong_counter_is_refused_even_with_right_authority(self):
        store, service = make(548)
        verify(service, "A-2")
        with self.assertRaises(Refused) as caught:
            service.desk_release(Actor("desk", "east-desk", "east"), "L-31", "A-2", "P-21")
        self.assertEqual(caught.exception.code, "wrong_custody")
        self.assertEqual(caught.exception.facts["custody"], {"mode": "desk", "venue": "west"})


class RestrictionTests(unittest.TestCase):
    def test_pending_freeze_blocks_unclear_group(self):
        store, service = make(555)
        verify(service, "A-4")
        with self.assertRaises(Refused) as caught:
            service.desk_release(Actor("desk", "east-desk", "east"), "L-32", "A-4", "P-22")
        self.assertEqual(caught.exception.code, "scope_pending")
        self.assertEqual(caught.exception.facts["pending"], ["E-13"])

    def test_cleared_peer_can_be_processed(self):
        store, service = make(562)
        verify(service, "A-4")
        released = service.desk_release(Actor("desk", "east-desk", "east"), "L-32", "A-4", "P-22")
        self.assertEqual(released["outcome"], "ok")

    def test_confirmed_restriction_blocks_designation(self):
        store, service = make(575)
        context = store.context(575)
        self.assertEqual(
            context.request_status(store.base("requests")["P-21"], "L-31", "A-2", "west")["reasons"],
            ["restricted_target"],
        )
        with self.assertRaises(Refused) as caught:
            service.registrar_designate(REG, "A-1", "L-31", "A-2", "west")
        self.assertEqual(caught.exception.code, "restricted_target")

    def test_restriction_scope_can_be_pupil_specific(self):
        store, service = make(570)
        service.registrar_limit(REG, "limited_confirmed", pupil_id="L-32")
        verify(service, "A-4")
        with self.assertRaises(Refused) as caught:
            service.desk_release(Actor("desk", "east-desk", "east"), "L-32", "A-4", "P-22")
        self.assertEqual(caught.exception.code, "restricted_target")

    def test_withdrawal_before_release_blocks_it(self):
        store, service = make(548)
        verify(service, "A-2")
        service.registrar_withdraw(REG, "P-21")
        with self.assertRaises(Refused) as caught:
            service.desk_release(Actor("desk", "west-desk", "west"), "L-31", "A-2", "P-21")
        self.assertEqual(caught.exception.code, "invalid_designation")
        self.assertIn("withdrawn", caught.exception.facts["reasons"])

    def test_withdrawal_after_release_is_refused(self):
        store, service = make(600)
        with self.assertRaises(Refused) as caught:
            service.registrar_withdraw(REG, "P-21")
        self.assertEqual(caught.exception.code, "already_released")


class ScopeTests(unittest.TestCase):
    def test_supervisor_resolution_clears_peer_through_registry(self):
        store, service = make(556)
        resolved = service.supervisor_resolve_scope(SUP, "L-32", "E-13", affected=False)
        self.assertEqual(resolved["ruled"], "unaffected")
        self.assertEqual(store.context(557).pending_affecting("L-32"), [])
        self.assertTrue(store.context(557).pending_affecting("L-31"))

    def test_exclusion_requires_a_named_pupil(self):
        store, service = make(556)
        with self.assertRaises(Refused) as caught:
            service.registrar_limit(REG, "outside_pending_scope")
        self.assertEqual(caught.exception.code, "empty_scope")

    def test_unlinked_confirmation_closes_only_matching_freeze(self):
        store, service = make(560)
        service.registrar_limit(REG, "limited_confirmed", pupil_id="L-31", adult_id="A-2")
        self.assertEqual(store.context(561).pending_at(), [])
        store2, service2 = make(560)
        service2.registrar_limit(REG, "limited_confirmed", pupil_id="L-32")
        self.assertEqual(store2.context(561).pending_at()[0]["id"], "E-13")

    def test_desk_verifies_a_presented_identity(self):
        store, service = make(546)
        verified = service.desk_verify(Actor("desk", "west-desk", "west"), "A-2")
        self.assertEqual(verified["by"], "west-desk")
        self.assertEqual(verified["verification"]["adult"], "A-2")
        store2 = Store(clock=lambda: 546)
        service2 = Service(store2)
        with self.assertRaises(NotAuthorized):
            service2.desk_verify(Actor("desk", "east-desk", ""), "A-2")

    def test_counter_can_see_why_a_picker_is_refused(self):
        store, service = make(548)
        check = service.desk_check_pickup(Actor("desk", "west-desk", "west"), "L-31", "A-2")
        self.assertFalse(check["pickup_allowed"])
        self.assertIn("identity_not_verified", check["blockers"])
        service.desk_verify(Actor("desk", "west-desk", "west"), "A-2")
        check = service.desk_check_pickup(Actor("desk", "west-desk", "west"), "L-31", "A-2")
        self.assertTrue(check["pickup_allowed"])
        service.desk_verify(Actor("desk", "west-desk", "west"), "A-3")
        check = service.desk_check_pickup(Actor("desk", "west-desk", "west"), "L-31", "A-3")
        self.assertFalse(check["pickup_allowed"])
        self.assertIn("notification_only", check["blockers"])

    def test_wrong_venue_picker_gets_next_step(self):
        store, service = make(548)
        service.desk_verify(Actor("desk", "east-desk", "east"), "A-2")
        claim = service.picker_status(Actor("delegate", "A-2"), "L-31", "east")
        self.assertFalse(claim["pickup_allowed"])
        self.assertIn("wrong_venue", claim["blockers"])
        self.assertIn("west", claim["next_step"])


class LateFactTests(unittest.TestCase):
    def test_late_receipt_does_not_reopen_handover(self):
        store, service = make(600)
        check = service.supervisor_confirm_late_receipt(SUP, "L-31", "E-12")
        self.assertTrue(check["superseded"])
        self.assertEqual(check["release"]["observation"]["id"], "E-15")

    def test_field_release_is_kept_as_incident_not_pending(self):
        store, service = make(600)
        trace = service.supervisor_trace(SUP, "L-31")
        self.assertFalse(trace["release_check"]["compliant"])
        self.assertIn("restricted_target", trace["release_check"]["violations"])
        self.assertEqual(trace["next_handler"], "supervisor")
        verify(service, "A-1")
        claim = store.context(600).claim("A-1", "L-31")
        self.assertIn("already_released", claim["blockers"])
        self.assertFalse(claim["pickup_allowed"])

    def test_submitting_late_fact_creates_ticket_and_keeps_handover(self):
        store, service = make(610)
        verify(service, "A-3")
        # 限制在 550 生效，但服务台到 610 才作为可信事实处理这笔交回。
        service.registrar_limit(REG, "limited_confirmed", pupil_id="L-32", observed_at=550)
        result = service.supervisor_submit_release(SUP, "L-32", "A-3", "east", "P-22", observed_at=560)
        self.assertEqual(result["outcome"], "incident")
        self.assertIn("restricted_target", result["release_check"]["violations"])
        self.assertEqual(result["ticket"]["owner"], "supervisor")
        state = store.replay_after()["L-32"]
        self.assertTrue(state["release"])
        self.assertIsNone(state["transfer"])

    def test_counter_can_submit_a_compliant_field_fact(self):
        store, service = make(560)
        service.desk_verify(Actor("desk", "east-desk", "east"), "A-4")
        result = service.supervisor_submit_release(
            Actor("desk", "east-desk", "east"), "L-32", "A-4", "east", observed_at=560
        )
        self.assertEqual(result["outcome"], "recorded")
        self.assertTrue(result["release_check"]["compliant"])
        self.assertEqual(result["action"]["basis"]["basis"], "guardian")
        self.assertNotIn("ticket", result)

    def test_counter_cannot_submit_for_another_venue(self):
        store, service = make(600)
        with self.assertRaises(NotAuthorized):
            service.supervisor_submit_release(
                Actor("desk", "east-desk", "east"), "L-32", "A-3", "west"
            )

    def test_late_receipt_after_physical_release_is_not_compliance(self):
        store, service = make(600)
        trace = service.supervisor_trace(SUP, "L-31")
        self.assertIn("E-12", [f["observation"] for f in trace["field_facts"]])
        self.assertEqual(trace["release_check"]["observation"], "E-15")


class TraceTests(unittest.TestCase):
    def test_trace_names_identity_authority_and_field_facts(self):
        store, service = make(600)
        trace = service.supervisor_trace(SUP, "L-31")
        self.assertIsNone(trace["identity_record"])
        self.assertIsNone(trace["authority_record"])
        kinds = {f["kind"] for f in trace["field_facts"]}
        self.assertTrue({"physically_released", "transfer_started", "transfer_received"} <= kinds)
        self.assertIn("restricted_target", trace["release_check"]["violations"])
        self.assertIn("no_valid_authority", trace["release_check"]["violations"])

    def test_trace_points_at_desks_for_active_transfer(self):
        store, service = make(535)
        trace = service.supervisor_trace(SUP, "L-31")
        self.assertEqual(trace["next_handler"], "west")
        self.assertIsNone(trace["release_check"])

    def test_trace_points_at_holding_desk_before_any_release(self):
        store, service = make(530)
        trace = service.supervisor_trace(SUP, "L-32")
        self.assertEqual(trace["next_handler"], "east")
        self.assertIsNone(trace["release_check"])
        self.assertIsNone(trace["authority_record"])


    def test_trace_reports_compliant_release(self):
        store, service = make(546)
        verify(service, "A-2")
        service.desk_release(Actor("desk", "west-desk", "west"), "L-31", "A-2", "P-21")
        trace = service.supervisor_trace(SUP, "L-31")
        self.assertTrue(trace["release_check"]["compliant"])
        self.assertEqual(trace["next_handler"], "none")
        self.assertEqual(trace["identity_record"]["id"], "V-1")
        self.assertEqual(trace["authority_record"], {"basis": "designation", "request": "P-21"})
        self.assertEqual(trace["release_check"]["authority"], {"basis": "designation", "record": "P-21"})


class AuditTests(unittest.TestCase):
    def test_release_records_who_what_and_on_what_basis(self):
        store, service = make(546)
        verify(service, "A-2")
        released = service.desk_release(Actor("desk", "west-desk", "west"), "L-31", "A-2", "P-21")
        decisions = [d for d in store.decisions if d["action"] == "desk_release"]
        self.assertEqual(len(decisions), 1)
        decision = decisions[0]
        self.assertEqual(decision["actor"], "west-desk")
        self.assertEqual(decision["basis"]["request"], "P-21")
        self.assertEqual(decision["identity"]["id"], "V-1")
        self.assertEqual(decision["custody"], {"mode": "desk", "venue": "west"})
        self.assertEqual(decision["observation"], released["observation"]["id"])

    def test_state_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            store = Store(state_path=path, clock=lambda: 548)
            service = Service(store)
            service.desk_start_transfer(Actor("desk", "east-desk", "east"), "L-32", "west")
            reloaded = Store(state_path=path, clock=lambda: 548)
            status = Service(reloaded).desk_status(Actor("desk", "east-desk", "east"), "L-32", "east")
            self.assertEqual(status["custody"]["mode"], "transfer")

    def test_no_real_credentials_are_stored(self):
        store, service = make(546)
        verify(service, "A-2")
        record = store.verifications[0]
        self.assertEqual(set(record), {"id", "adult", "at"})
        self.assertIsInstance(record["at"], int)


class ReplayTests(unittest.TestCase):
    def test_late_observation_does_not_rewind_custody(self):
        store, service = make(552)
        context = store.context(552)
        self.assertIsNone(context.replay()["L-31"]["release"])
        self.assertEqual(context.custody_of("L-31"), {"mode": "desk", "venue": "west"})
        self.assertNotIn("E-15", context.replay()["L-31"]["events"])

    def test_east_desk_cannot_release_after_west_took_custody(self):
        store, service = make(560)
        verify(service, "A-2")
        with self.assertRaises(Refused) as caught:
            service.desk_release(Actor("desk", "east-desk", "east"), "L-31", "A-2", "P-21")
        self.assertEqual(caught.exception.code, "already_released")

    def test_cleared_group_member_is_not_blocked_by_freeze(self):
        store, service = make(562)
        context = store.context(562)
        self.assertEqual(context.pending_affecting("L-32"), [])
        self.assertTrue(context.pending_affecting("L-31"))


if __name__ == "__main__":
    unittest.main()
