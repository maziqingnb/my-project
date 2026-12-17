from datetime import datetime, timedelta, timezone
from dataclasses import replace
import os
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from src.analysis.joint import build_joint_report, combine_ai_reviews
from src.analysis.llm import LLMClient, recommend_openai_review, _parse_picks
from src.models import OddsSnapshot, Recommendation


class JointTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 17, 11, tzinfo=timezone.utc)
        self.kickoff = (self.now + timedelta(hours=2)).isoformat()
        self.cfg = {"analysis": {"publish_hours": 6},
                    "competitions": [SimpleNamespace(key="league", name="联赛", sport="football")]}
        self.rule = Recommendation("id", "league", "Home", "Away", self.kickoff,
                                   "totals", "大球（3）", "over", "strong", 70, 3)
        self.ai = replace(self.rule, signals={"models": {"AI": {"market": "totals", "side": "over", "line": 3}}})
        self.first = OddsSnapshot("id", "league", "Home", "Away", self.kickoff, "book",
                                  (self.now - timedelta(hours=7)).isoformat(), total_line=2.75, over=0.9, under=0.95)
        self.last = replace(self.first, ts=(self.now - timedelta(minutes=15)).isoformat(),
                            total_line=3, over=0.87, under=1.0)

    def build(self, ai, *snaps):
        return build_joint_report(self.cfg, [self.rule], [ai] if ai else [],
                                  {"league": snaps}, self.now)["matches"]

    def test_joint_publishes_exact_agreement_with_quote(self):
        row, = self.build(self.ai, self.last, self.first)
        self.assertEqual(row["status"], "recommend")
        self.assertEqual(row["pick"], self.rule.pick)
        self.assertEqual(row["quote"]["first"], (2.75, 0.9, 0.95))
        self.assertEqual(row["quote"]["last"], (3, 0.87, 1.0))
        self.assertEqual(row["expires_at"], (self.now + timedelta(minutes=75)).isoformat())

    def test_conflict_or_unknown_line_never_recommends(self):
        opposing_vote = {"market": "totals", "side": "under", "line": 3}
        for ai in (None, replace(self.ai, side="under"), replace(self.ai, line=3.25),
                   replace(self.ai, signals={"models": {"AI": opposing_vote}}), replace(self.ai, signals={})):
            with self.subTest(ai=ai):
                row, = self.build(ai, self.first, self.last)
                self.assertEqual(row["status"], "pass")
                self.assertIsNone(row["pick"])

    def test_buyable_market_requires_fresh_same_book_two_sided_data(self):
        for last in (replace(self.last, bookmaker="other"), replace(self.last, under=None),
                     replace(self.last, ts=(self.now - timedelta(minutes=91)).isoformat())):
            with self.subTest(last=last):
                row, = self.build(self.ai, self.first, last)
                self.assertEqual(row["status"], "pass")

    def test_watch_is_not_a_pick_and_live_not_shown(self):
        row, = self.build(replace(self.ai, confidence="watch"), self.first, self.last)
        self.assertEqual(row["status"], "watch")
        self.assertIsNone(row["pick"])
        self.rule.kickoff = self.now.isoformat()
        self.assertEqual(self.build(self.ai, self.first, self.last), [])

    def test_openai_adds_a_vote_without_overwriting_existing_provider(self):
        new = replace(self.ai, signals={"models": {"OpenAI": {"market": "totals", "side": "over", "line": 3}}})
        together, = combine_ai_reviews([self.ai], [new])
        self.assertEqual(set(together.signals["models"]), {"AI", "OpenAI"})
        self.assertEqual(set(self.ai.signals["models"]), {"AI"})
        row, = self.build(together, self.first, self.last)
        self.assertEqual(row["status"], "recommend")

    def test_configured_openai_abstention_and_disagreement_cannot_be_strong(self):
        self.assertEqual(combine_ai_reviews([self.ai], None), [self.ai])
        missing, = combine_ai_reviews([self.ai], [])
        self.assertEqual(missing.confidence, "watch")
        disagrees = replace(self.ai, side="under", signals={"models": {
            "OpenAI": {"market": "totals", "side": "under", "line": 3}}})
        both, = combine_ai_reviews([self.ai], [disagrees])
        self.assertEqual(both.confidence, "pass")
        row, = self.build(both, self.first, self.last)
        self.assertEqual(row["status"], "pass")
        self.assertIn("OpenAI", row["reason"])

    def test_openai_is_optional_and_never_exposes_key(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            self.assertIsNone(recommend_openai_review({"joint_openai": {"model": "gpt-5-mini"}}, {}, {}))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "private"}), patch("src.analysis.llm.recommend_llm", return_value=[]) as call:
            self.assertEqual(recommend_openai_review({"joint_openai": {"model": "gpt-5-mini"}}, {}, {}), [])
            self.assertNotIn("private", str(call.call_args))

    def test_openai_api_uses_completion_token_parameter(self):
        client = LLMClient("openai", "gpt-5-mini", "https://api.openai.com/v1", "fake", client="openai_official")
        with patch("src.analysis.llm.requests.post") as post:
            post.return_value.json.return_value = {"choices": [{"message": {"content": "[]"}}]}
            self.assertEqual(client.complete("system", "input", max_tokens=500), "[]")
            self.assertEqual(post.call_args.kwargs["json"]["max_completion_tokens"], 500)
            self.assertNotIn("max_tokens", post.call_args.kwargs["json"])

    def test_wrong_market_side_is_invalid(self):
        self.assertEqual(_parse_picks('[{"fixture":"id","market":"totals","side":"away"}]'), {})


if __name__ == "__main__":
    unittest.main()
