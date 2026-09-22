"""
Triage tests. Offline — no GHL, no county calls.

The ones that matter most are in `TestDoNotCall`: the whole point of that code
is that a probate or bereavement thread never appears as a lead to phone.
"""

from __future__ import annotations

import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from comping import Subject  # noqa: E402
from comping.clean import months_between  # noqa: E402
from comping.filters import STAGES, apply_stage  # noqa: E402
from comping.models import Comp  # noqa: E402
from triage import flags  # noqa: E402
from triage.callist import build_lead, held_leads, priority, sort_leads  # noqa: E402
from triage.ghl_read import (  # noqa: E402
    contact_address, contact_name, last_inbound_text, replied_conversations,
)
from triage.report import rank_parcels, render_markdown, render_text  # noqa: E402

AS_OF = date(2026, 9, 11)


def comp(address="0 Test Rd", price=45000.0, acres=0.27, sold=(2026, 6, 1), dist=None):
    c = Comp(address=address, price=price, acres=acres, sold=date(*sold))
    c.months_old = months_between(c.sold, AS_OF)
    c.distance_mi = dist
    return c


def msg(body, inbound=True):
    return {"direction": "inbound" if inbound else "outbound", "body": body}


class TestDoNotCall(unittest.TestCase):
    def test_bereavement_is_caught(self):
        f = flags.scan(["My husband passed last year, the property is in probate"])
        self.assertIn("death", f)
        self.assertIn("probate", f)
        self.assertTrue(flags.do_not_call(f))

    def test_attorney_is_caught(self):
        self.assertTrue(flags.do_not_call(flags.scan(["talk to my attorney"])))

    def test_hostility_is_caught(self):
        for t in ["how did you get this number", "stop texting me", "this is a scam"]:
            self.assertTrue(flags.do_not_call(flags.scan([t])), t)

    def test_crude_dismissal_is_caught(self):
        # Showed up unflagged in a live run against the real inbox.
        for t in ["Suck a dic", "suck my dick", "what an asshole"]:
            self.assertTrue(flags.do_not_call(flags.scan([t])), t)

    def test_opt_out_language_is_caught(self):
        self.assertTrue(flags.do_not_call(flags.scan(["STOP"])))
        self.assertTrue(flags.do_not_call(flags.scan(["please remove me"])))

    def test_an_ordinary_seller_is_not_flagged(self):
        for t in ["Maybe, what are you offering?",
                  "I might sell. Call me after 5.",
                  "Yes I still own it, about an acre"]:
            self.assertEqual(flags.scan([t]), {}, t)

    def test_flagged_lead_is_removed_from_the_call_list(self):
        lead = build_lead(
            {"id": "c1", "contactId": "x"},
            {"id": "x", "firstName": "A", "lastName": "B"},
            [msg("my father passed away and it's in probate")],
            {"route": "none", "parcels": [], "owner": None, "error": None},
            [], AS_OF,
        )
        self.assertTrue(lead["do_not_call"])
        self.assertEqual(lead["priority"], 0)
        self.assertEqual(sort_leads([lead]), [])
        self.assertEqual(len(held_leads([lead])), 1)

    def test_only_inbound_text_is_scanned(self):
        """Our own outbound copy must not trip the filter."""
        lead = build_lead(
            {"id": "c1", "contactId": "x"},
            {"id": "x", "firstName": "A", "lastName": "B"},
            [msg("Reply STOP to opt out. Are you the owner?", inbound=False),
             msg("yes I own it")],
            {"route": "none", "parcels": [], "owner": None, "error": None},
            [], AS_OF,
        )
        self.assertFalse(lead["do_not_call"])

    def test_held_leads_never_render_in_the_call_list_body(self):
        held = build_lead(
            {"id": "c1", "contactId": "x"},
            {"id": "x", "firstName": "Grieving", "lastName": "Widow"},
            [msg("my wife died, this is her land")],
            {"route": "none", "parcels": [], "owner": None, "error": None},
            [], AS_OF,
        )
        out = render_text(sort_leads([held]), held=held_leads([held]))
        self.assertIn("DO NOT CALL", out)
        self.assertIn("CALL LIST — 0 lead(s)", out)


class TestSharedPoolDistanceRule(unittest.TestCase):
    """
    Regression: an unplaceable comp is kept when the pool was built for this
    subject, and dropped when one county-wide pool is reused for many parcels.
    """

    def setUp(self):
        self.subject = Subject(address="s", acres=0.27, lat=30.48, lon=-81.62)
        self.stage = STAGES[0]

    def test_kept_when_the_pool_is_subject_specific(self):
        c = comp(dist=None)
        self.assertEqual(len(apply_stage([c], self.subject, self.stage, keep_unplaced=True)), 1)

    def test_dropped_when_the_pool_is_shared(self):
        c = comp(dist=None)
        self.assertEqual(len(apply_stage([c], self.subject, self.stage, keep_unplaced=False)), 0)

    def test_placed_comps_are_unaffected(self):
        near, far = comp(dist=1.0), comp(dist=9.0)
        for keep in (True, False):
            got = apply_stage([near, far], self.subject, self.stage, record=False, keep_unplaced=keep)
            self.assertEqual(len(got), 1)


class TestParcelRanking(unittest.TestCase):
    def test_valued_vacant_land_comes_first(self):
        house = {"is_vacant": False, "acres": 2.0, "address": "house"}
        bare = {"is_vacant": True, "acres": 0.3, "address": "bare"}
        valued = {"is_vacant": True, "acres": 0.25, "address": "valued", "comp": {"value": 45000}}
        order = [p["address"] for p in rank_parcels([house, bare, valued])]
        self.assertEqual(order, ["valued", "bare", "house"])

    def test_higher_value_ranks_above_lower(self):
        lo = {"is_vacant": True, "address": "lo", "comp": {"value": 20000}}
        hi = {"is_vacant": True, "address": "hi", "comp": {"value": 80000}}
        self.assertEqual([p["address"] for p in rank_parcels([lo, hi])], ["hi", "lo"])


class TestPriority(unittest.TestCase):
    def _lead(self, **kw):
        base = {"route": "address", "parcels": [], "best": None}
        base.update(kw)
        return base

    def test_confirmed_valuable_parcel_outranks_nothing_found(self):
        good = self._lead(
            best={"value": 80000, "confidence": "good"},
            parcels=[{"quality": 0.9, "is_vacant": True}],
        )
        bare = self._lead(route="none")
        self.assertGreater(priority(good), priority(bare))

    def test_priority_is_bounded(self):
        for lead in (self._lead(), self._lead(best={"value": 10 ** 9, "confidence": "good"},
                                              parcels=[{"quality": 1.0, "is_vacant": True}])):
            self.assertTrue(1 <= priority(lead) <= 5)

    def test_several_vacant_parcels_helps(self):
        one = self._lead(parcels=[{"quality": 0.7, "is_vacant": True}])
        many = self._lead(parcels=[{"quality": 0.7, "is_vacant": True}] * 3)
        self.assertGreaterEqual(priority(many), priority(one))


class TestGhlShaping(unittest.TestCase):
    def test_replied_filter(self):
        # "inboundMessageCount" doesn't exist in GHL's real response (confirmed
        # live) -- the real field is "unreadCount". This fixture matches the
        # actual API shape rather than the field name replied_conversations()
        # used to check.
        convos = [
            {"id": 1, "lastMessageDirection": "inbound"},
            {"id": 2, "lastMessageDirection": "outbound"},
            {"id": 3, "lastMessageDirection": "outbound", "unreadCount": 2},
            {"id": 4},
        ]
        self.assertEqual([c["id"] for c in replied_conversations(convos)], [1, 3, 4])

    def test_address_is_assembled_from_parts(self):
        self.assertEqual(
            contact_address({"address1": "1 A St", "city": "Jacksonville",
                             "state": "FL", "postalCode": "32218"}),
            "1 A St, Jacksonville, FL, 32218",
        )

    def test_name_falls_back(self):
        self.assertEqual(contact_name({}), "(no name)")
        self.assertEqual(contact_name({"firstName": "Pat"}), "Pat")

    def test_last_inbound_ignores_our_own_messages(self):
        msgs = [msg("ours", inbound=False), msg("theirs"), msg("ours again", inbound=False)]
        self.assertEqual(last_inbound_text(msgs), "theirs")


class TestRenderersRun(unittest.TestCase):
    def test_both_renderers_handle_an_empty_inbox(self):
        for render in (render_text, render_markdown):
            out = render([], held=[])
            self.assertIn("0 lead", out)


if __name__ == "__main__":
    unittest.main()
