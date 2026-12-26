"""Acceptance checks for isolated multi-role script review packets."""
import unittest

from video_flow.contracts import FlowError
from video_flow.review_flow import ROLES, aggregate_reviews, build_review_plan, validate_role_review


STORY = {
    "type": "story",
    "items": [
        {"id": "SC01", "scene_goal": "introduce", "action": "A person opens a package", "duration_ms": 4000},
        {"id": "SC02", "scene_goal": "resolve", "action": "The person uses the product", "duration_ms": 4000},
    ],
}
BRIEF = {
    "title": "Test", "goal": "brand", "distribution": "vertical", "duration_seconds": 8,
    "constraints": ["Show the product"], "facts": [{"claim": "works", "source": "source"}],
}


def role_review(packet, *, reviewer_id=None, verdict="pass", finding=None, score=3):
    role = packet["role"]
    result = {
        "type": "script_role_review", "role": role, "reviewer_id": reviewer_id or f"reviewer-{role}",
        "target_sha256": packet["target_sha256"], "coverage": ["SC01", "SC02"], "verdict": verdict,
        "criteria": [{"name": name, "score": score, "evidence": f"SC01 supports {name}."}
                     for name in packet["review_criteria"]],
        "findings": [] if finding is None else [finding],
    }
    if role == "audience":
        result["audience_observations"] = {
            "story_summary": "A person opens and uses a product.",
            "main_character_goal": "Use the product.",
            "product_or_theme": "A product demonstration.",
            "memorable_element": "Opening the package.",
            "unclear_moments": [], "attention_risk": "The opening needs a clear visual hook.",
        }
    return result


class ReviewFlowTests(unittest.TestCase):
    def setUp(self):
        self.plan = build_review_plan(STORY, brief=BRIEF, route={"id": "script-ad"})
        self.packets = {packet["role"]: packet for packet in self.plan["packets"]}

    def test_blind_reviewer_receives_story_only(self):
        audience = self.packets["audience"]
        self.assertEqual(audience["context_mode"], "fresh")
        self.assertEqual(set(audience["inputs"]), {"story"})
        self.assertNotIn("brief", audience["inputs"])
        self.assertEqual(set(self.packets), set(ROLES))

    def test_all_role_reviews_pass_the_story_gate(self):
        bundle = aggregate_reviews(self.plan, [role_review(packet) for packet in self.packets.values()])
        self.assertEqual(bundle["verdict"], "pass")
        self.assertEqual(bundle["gate"]["status"], "pass")
        self.assertEqual(bundle["repair_brief"], [])

    def test_blocking_evidence_reopens_story_with_bounded_repair(self):
        issue = {
            "location": "SC02", "severity": "P1", "observation": "The resolution appears without a cause.",
            "evidence": "SC01 only opens the package.", "repair_goal": "Add an observable cause before use.",
            "acceptance": "SC02 follows a visible trigger from SC01.",
        }
        reviews = [role_review(packet, verdict="revise", finding=issue) if role == "script_doctor"
                   else role_review(packet) for role, packet in self.packets.items()]
        bundle = aggregate_reviews(self.plan, reviews)
        self.assertEqual(bundle["verdict"], "revise")
        self.assertEqual(bundle["gate"]["reopen_stage"], "story")
        self.assertEqual(bundle["repair_brief"][0]["location"], "SC02")

    def test_reviewer_identity_cannot_be_reused_across_roles(self):
        reviews = [role_review(packet, reviewer_id="one-reviewer") for packet in self.packets.values()]
        with self.assertRaisesRegex(FlowError, "independent reviewer_id"):
            aggregate_reviews(self.plan, reviews)

    def test_role_result_cannot_claim_pass_with_low_score(self):
        with self.assertRaisesRegex(FlowError, "pass cannot"):
            validate_role_review(role_review(self.packets["director"], score=2), self.packets["director"])
