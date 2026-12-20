from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
import os
import unittest
from unittest.mock import patch

from src import config
from src.analysis.joint import combine_ai_reviews, publish_joint_report
from src.analysis.llm import recommend_openai_review
from src.analysis.newapi import ENDPOINT
from src.models import OddsSnapshot


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load_config()
        self.cfg["joint_openai"] = {"provider": "ddaigpt", "model": "gpt-6.2-sol"}
        now = datetime.now(timezone.utc)
        self.snap = OddsSnapshot("example", "poland", "A", "B", (now + timedelta(hours=1)).isoformat(),
                                 "book", now.isoformat(), 0.5, .9, .96, 3, .95, .9)
        self.vote = dict(fixture="example", market="totals", side="over", line=3, confidence="strong",
                         score=71, reason="场均进球和盘口变化同向。")
        self.audit = {}
        self.env = {"GITHUB_ACTIONS": "true", "GITHUB_REPOSITORY": "maziqingnb/my-project",
                    "OPENAI_API_KEY": "fixture-dummy-token"}

    def simulate(self, answers, status=200, env=None):
        with patch.dict(os.environ, self.env if env is None else env, clear=True), \
                patch("src.analysis.newapi.time.sleep"), patch("src.analysis.newapi.requests.post") as send:
            send.return_value.status_code = status
            send.return_value.json.return_value = {"choices": [{"message": {"content": json.dumps(answers)}}]}
            recs = recommend_openai_review(self.cfg, {}, {"poland": [self.snap]}, self.audit)
        return send, recs

    def test_one_request_to_confirmed_host_returns_separate_vote(self):
        send, recs = self.simulate([self.vote])
        send.assert_called_once()
        self.assertEqual(send.call_args.args, (ENDPOINT,))
        self.assertEqual(ENDPOINT, "https://api.ddaigpt.cn/v1/chat/completions")
        self.assertIs(send.call_args.kwargs["allow_redirects"], False)
        self.assertEqual(send.call_args.kwargs["json"]["model"], "gpt-6.2-sol")
        self.assertEqual(self.audit["status"], "ok")
        self.assertEqual(self.audit["picks"], 1)
        self.assertIn("New API · gpt-6.2-sol", recs[0].signals["models"])
        with patch("src.analysis.joint.write_json"):
            report = publish_joint_report(self.cfg, [], recs, {"poland": [self.snap]}, self.audit)
        self.assertNotIn("fixture-dummy-token", json.dumps(report))
        self.assertNotIn("fixture-dummy-token", json.dumps(send.call_args.kwargs["json"]))

    def test_explicit_pass_is_not_a_transport_error(self):
        _, recs = self.simulate([dict(fixture="example", market="pass", reason="信号不足")])
        self.assertEqual(self.audit["status"], "ok")
        self.assertEqual(self.audit["abstentions"], 1)
        self.assertFalse(recs)

    def test_wrong_line_and_duplicate_or_unknown_fixture_rejected(self):
        for data in ([dict(self.vote, line=2.5)], [self.vote, self.vote], [dict(self.vote, fixture="other")]):
            _, recs = self.simulate(data)
            self.assertFalse(recs)
            self.assertEqual(self.audit["status"], "invalid")

    def test_denials_and_redirects_never_become_votes(self):
        for status in (302, 401, 403, 429, 500):
            out = StringIO()
            with redirect_stdout(out):
                send, recs = self.simulate([self.vote], status)
            self.assertEqual(send.call_count, 3 if status in (429, 500) else 1)
            self.assertFalse(recs)
            self.assertEqual(self.audit["status"], "error")
            self.assertNotIn("fixture-dummy-token", out.getvalue())

    def test_no_ambient_key_forwarding_and_no_empty_batch(self):
        for env in ({"OPENAI_API_KEY": "not-a-gateway-token"}, dict(self.env, GITHUB_REPOSITORY="elsewhere/fork")):
            send, _ = self.simulate([], env=env)
            send.assert_not_called()
        with patch.dict(os.environ, self.env, clear=True), patch("src.analysis.newapi.requests.post") as send:
            self.assertEqual(recommend_openai_review(self.cfg, {}, {}, self.audit), [])
            self.assertEqual(self.audit["status"], "no_matches")
            send.assert_not_called()

    def test_opposite_vote_blocks_joint_pick(self):
        _, old = self.simulate([dict(self.vote, side="under")])
        _, new = self.simulate([self.vote])
        result, = combine_ai_reviews(old, new, self.audit)
        self.assertEqual(result.confidence, "pass")
        self.assertIn("New API", result.reasons[0])
