"""Tests for engineer feedback, versioned edits, branch interception and memory governance."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import klayout.db as db

from engine.compiler.complex_geom import evaluate_r02_regions
from engine.feedback import FeedbackError
from engine.feedback.store import ActorContext, FeedbackStore


def _eval_r02_boxes(boxes: list[list]) -> dict:
    regs = {name: db.Region() for name in "ABCDE"}
    for layer, l, b, r, t in boxes:
        regs[layer].insert(db.Box(l, b, r, t))
    obs = evaluate_r02_regions(regs)
    first = obs["componentVerdicts"][0]
    return {"branch": {"P": first["P"], "Q": first["Q"], "X": first["X"]}, "intent": obs["intent"]}


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db_path = Path(self._tmp.name) / "feedback.db"
        self.alice = ActorContext("t1", "p1", "alice", "engineer")
        self.bob = ActorContext("t1", "p1", "bob", "engineer")
        self.lead = ActorContext("t1", "p1", "lead", "maintainer")
        self.other = ActorContext("t1", "p2", "mallory", "maintainer")

    def test_stage1_personal_display_preference_isolation_and_persistence(self):
        store = FeedbackStore(self.db_path)
        store.set_display_preference(self.alice, "good_side", "left")
        store.set_display_preference(self.bob, "good_side", "right")
        store.close()

        # Reopen simulates Worker restart
        reopened = FeedbackStore(self.db_path)
        self.addCleanup(reopened.close)
        self.assertEqual(reopened.get_display_preference(self.alice, "good_side"), "left")
        self.assertEqual(reopened.get_display_preference(self.bob, "good_side"), "right")
        # Revoking Alice does not affect Bob
        reopened.revoke_policy(self.alice, "pref:alice:good_side", 1)
        self.assertEqual(reopened.get_display_preference(self.alice, "good_side", default="left"), "left")
        self.assertEqual(reopened.get_display_preference(self.bob, "good_side"), "right")

    def test_stage2_branch_change_interception_cas_idempotency_and_late_drc(self):
        store = FeedbackStore(self.db_path)
        self.addCleanup(store.close)
        # R02 LOW: A=[0,25]x[0,20], B=[5,35]x[-5,25], C=[0,16]x[-5,25], E=[0,40]x[0,40]
        low_boxes = [["A", 0, 0, 25, 20], ["B", 5, -5, 35, 25], ["C", 0, -5, 16, 25], ["E", 0, 0, 40, 40]]
        store.create_pattern(
            self.alice, "R02_LOW", "R02@1", "plan1", 1, low_boxes,
            {"P": True, "Q": True, "X": False}, "BAD", revision=3,
        )

        # Moving A's top edge down 1 grid (20 -> 19) flips Q from True to False!
        prev = store.preview_modify(
            self.alice, "R02_LOW", 3,
            {"op": "resize_edge", "layer": "A", "index": 0, "edge": "top", "deltaGrid": -1},
            _eval_r02_boxes,
        )
        self.assertTrue(prev["branchChanged"])
        self.assertEqual(prev["candidateKind"], "Q_OFF")
        self.assertEqual(prev["newIntent"], "INACTIVE")

        # Overwriting original LOW is blocked; saving as new Q_OFF candidate succeeds and preserves v3.
        with self.assertRaisesRegex(FeedbackError, "BRANCH_CHANGED"):
            store.confirm_modify(self.alice, prev["previewId"], 3, "k1", save_as_new_case=False)
        saved = store.confirm_modify(self.alice, prev["previewId"], 3, "k1", save_as_new_case=True)
        self.assertEqual(saved["patternId"], "R02_LOW__Q_OFF")
        # Idempotent replay returns same result without creating another revision
        replay = store.confirm_modify(self.alice, prev["previewId"], 3, "k1", save_as_new_case=True)
        self.assertEqual(replay, saved)
        with self.assertRaisesRegex(FeedbackError, "IDEMPOTENCY_CONFLICT"):
            store.confirm_modify(self.alice, prev["previewId"], 3, "k1", save_as_new_case=False)

        # Non-branch-changing edit: two concurrent clients race on v3 -> only one writes v4.
        p1 = store.preview_modify(
            self.alice, "R02_LOW", 3,
            {"op": "translate", "layer": "E", "index": 0, "dxGrid": 1, "dyGrid": 0},
            _eval_r02_boxes,
        )
        p2 = store.preview_modify(
            self.bob, "R02_LOW", 3,
            {"op": "translate", "layer": "E", "index": 0, "dxGrid": 2, "dyGrid": 0},
            _eval_r02_boxes,
        )
        res4 = store.confirm_modify(self.alice, p1["previewId"], 3, "k_v4a")
        self.assertEqual(res4["revision"], 4)
        with self.assertRaisesRegex(FeedbackError, "REVISION_CONFLICT"):
            store.confirm_modify(self.bob, p2["previewId"], 3, "k_v4b")

        # Late DRC result for v3 attaches strictly to v3, never overwriting v4.
        store.attach_drc_result(self.alice, "R02_LOW", 3, {"actual": "ERROR"})
        self.assertEqual(store.get_revision(self.alice, "R02_LOW", 3)["drcResult"], {"actual": "ERROR"})
        self.assertIsNone(store.get_revision(self.alice, "R02_LOW", 4)["drcResult"])

    def test_stage3_template_isolation_team_approval_disputes_and_authz(self):
        store = FeedbackStore(self.db_path)
        self.addCleanup(store.close)
        base_case = {
            "boxes": [["A", 0, 0, 25, 20], ["B", 5, -5, 35, 25], ["C", 0, -5, 16, 25], ["E", 0, 0, 40, 40]],
            "branch": {"P": True, "Q": True, "X": False},
        }
        store.create_pattern(self.alice, "R02_LOW", "R02@1", "plan1", 1, base_case["boxes"], base_case["branch"], "BAD")

        # Personal extra_case template is visible only to Alice
        pol = store.propose_policy(
            self.alice, "extra.shift_e", "personal",
            {"ruleRevision": "R02@1", "templateVersion": 2},
            {"op": "translate", "layer": "E", "index": 0, "dxGrid": 1, "dyGrid": 0},
            ["same_branch"],
        )
        store.confirm_personal_policy(self.alice, pol["policyId"], pol["version"])
        self.assertEqual(len(store.list_policies(self.alice)), 1)
        self.assertEqual(len(store.list_policies(self.bob)), 0)
        self.assertEqual(len(store.list_policies(self.other)), 0)

        # Matching version applies; bumped templateVersion skips and logs reason
        applied = store.apply_policies(self.alice, "j1", "R02@1", 2, base_case, _eval_r02_boxes, 1)
        self.assertEqual(len(applied["extras"]), 1)
        skipped = store.apply_policies(self.alice, "j2", "R02@1", 3, base_case, _eval_r02_boxes, 1)
        self.assertEqual(len(skipped["extras"]), 0)
        self.assertEqual(skipped["logs"][0]["reason"], "VERSION_MISMATCH")

        # Team policy requires maintainer approval matching content digest
        team = store.propose_policy(
            self.alice, "team.shift_e", "team",
            {"ruleRevision": "R02@1", "templateVersion": 2},
            {"op": "translate", "layer": "E", "index": 0, "dxGrid": 2, "dyGrid": 0},
            ["same_branch"],
        )
        with self.assertRaisesRegex(FeedbackError, "REQUIRES_MAINTAINER_APPROVAL"):
            store.confirm_personal_policy(self.alice, team["policyId"], team["version"])
        with self.assertRaisesRegex(FeedbackError, "FORBIDDEN"):
            store.approve_team_policy(self.alice, team["policyId"], team["version"], team["contentSha256"])
        with self.assertRaisesRegex(FeedbackError, "APPROVAL_DIGEST_MISMATCH"):
            store.approve_team_policy(self.lead, team["policyId"], team["version"], "deadbeef")
        store.approve_team_policy(self.lead, team["policyId"], team["version"], team["contentSha256"])
        self.assertEqual([p["policyId"] for p in store.list_policies(self.bob)], ["team.shift_e"])

        # Cross-project access is forbidden
        with self.assertRaisesRegex(FeedbackError, "FORBIDDEN"):
            store.get_revision(self.other, "R02_LOW", 1)

        # RULE_DISPUTE does not create a memory policy
        before = len(store.list_policies(self.alice))
        dispute = store.record_rule_dispute(self.alice, "R02_LOW", 1, "AND should select whole shape")
        self.assertEqual(dispute["status"], "REVIEW_REQUIRED")
        self.assertEqual(len(store.list_policies(self.alice)), before)


if __name__ == "__main__":
    unittest.main()
