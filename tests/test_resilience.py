import json
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from io import StringIO
from contextlib import redirect_stdout
import os
import unittest
from unittest.mock import patch, Mock
import requests
from src import config
from src.models import OddsSnapshot
from src.analysis.newapi import review
from src.analysis.joint import combine_ai_reviews, publish_joint_report


class Resilience(unittest.TestCase):
    def setUp(self):
        self.cfg = config.load_config()
        self.cfg["joint_openai"]["max_matches"] = 10  # keep the explicit batching regression below
        now = datetime.now(timezone.utc)
        self.snap = OddsSnapshot('id', 'epl', 'A', 'B', (now+timedelta(hours=1)).isoformat(),
                                 'book', now.isoformat(), 0.5, 0.9, 0.85, 3.0, 0.98, 0.87)
        self.audit, self.sent = {}, []

    def run_gateway(self, codes, n):
        def post(url, **kwargs):
            fixtures = [m['fixture'] for m in json.loads(kwargs['json']['messages'][1]['content'])]
            self.sent.append(fixtures)
            self.assertEqual(kwargs['timeout'], (10, 180))
            code = codes[len(self.sent)-1]
            if code == 'timeout':
                raise requests.ReadTimeout('mock-private-credential')
            if code == 'quota':
                r = Mock(status_code=429, headers={})
                r.json.return_value = {'error': {'code': 'insufficient_quota', 'message':'mock-private-credential'}}
                return r
            if isinstance(code, int):
                r = Mock(status_code=code, headers={'Retry-After':'7'})
                r.json.return_value = {'error':{'message':'mock-private-credential'}}
                return r
            votes = [{'fixture':f,'market':'totals','side':'over','score':65,'confidence':'strong',
                      'line':3.0,'reason':'test'} for f in fixtures]
            if code == 'partial': votes = votes[:1]
            r=Mock(status_code=200)
            r.json.return_value={'choices':[{'message':{'content':json.dumps(votes)}}]}
            return r
        snaps=[replace(self.snap,fixture_key=f'game{i}') for i in range(n)]
        output=StringIO()
        with patch.dict(os.environ, {'DDAIGPT_API_KEY':'mock-private-credential'},clear=True), \
             patch('src.analysis.newapi.requests.post',side_effect=post), \
             patch('src.analysis.newapi.time.sleep') as wait, redirect_stdout(output):
            recs=review(self.cfg,{}, {'epl':snaps},self.audit)
            self.delays=[c.args[0] for c in wait.call_args_list]
        self.assertNotIn('mock-private-credential',output.getvalue()+str(self.audit))
        return recs

    def test_ten_games_retries_only_the_failed_batch(self):
        recs=self.run_gateway(['ok','timeout',503,'ok','ok','ok'],12)
        self.assertEqual([len(x) for x in self.sent],[3,3,3,3,3,1])
        self.assertEqual(self.sent[1],self.sent[3])
        self.assertEqual(len(recs),10)
        self.assertEqual(self.audit['retries'],2)
        self.assertEqual(self.delays,[2,7])
        self.assertEqual(self.audit['status'],'ok')

    def test_partial_timeout_preserves_other_batches(self):
        recs=self.run_gateway(['ok','timeout','timeout','timeout','ok'],7)
        self.assertEqual(self.audit['errors'],{'timeout':3})
        self.assertEqual(self.audit['status'],'partial')
        self.assertEqual(len(recs),4)
        old = [replace(recs[0],fixture_key='game3',signals={'models':{'kimi':{'side':'over'}}})]
        merged=combine_ai_reviews(old,recs,self.audit)
        with patch('src.analysis.joint.write_json'):
            report=publish_joint_report(self.cfg, old,merged,{},self.audit)
        row=next(r for r in report['matches'] if r['fixture_key']=='game3')
        self.assertEqual(row['extra_status'],'timeout')
        self.assertEqual(row['ai']['models'],['kimi'])
        self.assertIsNone(row['pick'])
        self.assertNotIn('mock-private-credential',str(report))

    def test_permanent_failures_stop_without_retry(self):
        for code,kind in [('quota','quota'),(401,'authentication'),(403,'forbidden')]:
            self.sent.clear()
            self.assertFalse(self.run_gateway([code],7))
            self.assertEqual(self.audit['errors'],{kind:7})
            self.assertEqual(self.audit['attempts'],1)

    def test_partial_response_not_resent(self):
        self.assertEqual(len(self.run_gateway(['partial','ok'],4)),2)
        self.assertEqual(self.audit['errors'],{'invalid':2})
        self.assertEqual(self.audit['attempts'],2)
