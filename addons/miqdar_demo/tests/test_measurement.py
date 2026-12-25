"""M03: normal, replayed, conflicting and stale measurements."""
from datetime import date

from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from ..diagram import sketch
from .common import SEPTEMBER, MiqdarCase

DAY = date(2026, 9, 20)


@tagged("post_install", "-at_install", "miqdar")
class Measurements(MiqdarCase):
    def setUp(self):
        super().setUp()
        self.story = self.contract()
        self.story.on(SEPTEMBER[1])

    def send(self, *items):
        return [row["status"] for row in self.story.measure(*items, validate=False)]

    def count(self):
        return self.env["miqdar.measurement"].search_count([("contract_id", "=", self.story.contract.id)])

    def test_replay_returns_the_same_record(self):
        item = self.story.item("F01", "10", DAY)
        first, again = (self.story.measure(item, validate=False)[0] for _ in range(2))
        self.assertEqual((first["status"], again["status"], first["id"]), ("created", "existing", again["id"]))
        self.assertEqual(self.count(), 1)

    def test_same_revision_with_other_content_conflicts(self):
        self.send(self.story.item("F01", "10", DAY))
        self.assertEqual(self.send(self.story.item("F01", "11", DAY)), ["conflict"])
        self.assertEqual(self.count(), 1)

    def test_new_revision_replaces_and_old_one_is_stale(self):
        old, new = self.story.item("F01", "10", DAY), self.story.item("F01", "12", DAY, revision=2)
        self.assertEqual(self.send(old, new, old), ["created", "created", "stale"])
        current = self.env["miqdar.measurement"].search([
            ("contract_id", "=", self.story.contract.id), ("state", "=", "submitted")])
        self.assertEqual(current.mapped("quantity"), [12])

    def test_a_bad_item_does_not_stop_the_batch(self):
        bad = {**self.story.item("F01", "1", DAY, tag="x"), "quantity": "-4"}
        extra = {**self.story.item("F01", "1", DAY, tag="y"), "rate": "1"}
        half_door = self.story.item("D03", "1.5", DAY)
        future = self.story.item("C02", "1", date(2026, 10, 2))
        good = self.story.item("C02", "5", DAY)
        self.assertEqual(self.send(bad, extra, half_door, future, good), ["rejected"] * 4 + ["created"])
        self.assertEqual(self.count(), 1)

    def test_over_scope(self):
        self.assertEqual(self.send(
            self.story.item("F01", "600", DAY, tag="a"), self.story.item("F01", "400.001", DAY, tag="b")),
            ["created", "rejected"])

    def test_file_policy(self):
        item = self.story.item("F01", "10", DAY)
        item["evidence"][0]["content"] = "PHN2Zz48L3N2Zz4="  # an SVG
        self.assertEqual(self.send(item), ["rejected"])

    def test_only_the_assigned_engineer(self):
        items = [self.story.item("F01", "10", DAY)]
        intake = self.env["miqdar.measurement"]
        with self.assertRaises(AccessError):
            self.story.as_("surveyor", intake).intake_batch(items)
        self.story.as_("controller", self.story.contract).engineer_ids = [(5,)]
        self.assertEqual(self.story.as_("engineer", intake).intake_batch(items)[0]["status"], "rejected")

    def test_engineer_cannot_set_workflow_fields(self):
        values = {"contract_id": self.story.contract.id, "scope_line_id": self.story.scope("F01").id,
                  "work_date": DAY, "location": "L1", "quantity": 5}
        model = self.story.as_("engineer", self.env["miqdar.measurement"])
        with self.assertRaises(AccessError):
            model.create({**values, "state": "submitted"})
        with self.assertRaises(AccessError):
            model.with_context(default_state="submitted").create(values)
        draft = model.create(values)
        draft.action_submit()
        with self.assertRaises((AccessError, UserError)):
            draft.quantity = 50

    def test_evidence_needs_another_person(self):
        self.send(self.story.item("F01", "10", DAY))
        evidence = self.env["miqdar.evidence"].search([("measurement_id.contract_id", "=", self.story.contract.id)])
        with self.assertRaises(AccessError):
            self.story.as_("engineer", evidence).action_validate()
        self.story.as_("surveyor", evidence).action_validate()
        self.assertEqual(evidence.state, "valid")

    def test_evidence_of_a_submitted_measurement_is_closed(self):
        self.send(self.story.item("F01", "10", DAY))
        measurement = self.env["miqdar.measurement"].search([("contract_id", "=", self.story.contract.id)])
        with self.assertRaises((AccessError, UserError)):
            self.story.as_("engineer", self.env["miqdar.evidence"])._from_bytes(
                sketch("late", 1), name="late.png", measurement_id=measurement.id, covered_qty=5)
