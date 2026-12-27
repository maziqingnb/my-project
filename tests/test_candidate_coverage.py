import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from src.analysis.joint import matched_rule_candidates, combine_ai_reviews, build_joint_report
from src.analysis.llm import _collect_matches
from src.analysis.newapi import _answers
from src.models import Competition, OddsSnapshot, Recommendation


class CandidateCoverage(TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.ko = (self.now+timedelta(hours=2)).isoformat()
        self.comp = Competition('cup', 'Cup', 'cup')
        self.cfg = dict(competitions=[self.comp],analysis=dict(publish_hours=6,form_matches=5,h2h_matches=5))
        self.h = Recommendation(fixture_key='key',competition='cup',home='A',away='B',kickoff=self.ko,
                                market='handicap',pick='Away +1.5',side='away',line=-1.5,confidence='strong',score=73.)
        self.t = replace(self.h,market='totals',pick='Over 3',side='over',line=3,score=75.)
        self.ai = replace(self.h, signals={'models': {'a': {'market':'handicap','side':'away','line':-1.5}}})
        self.snaps = [OddsSnapshot('key','cup','A','B',self.ko,'book',(self.now-timedelta(minutes=n)).isoformat(),
                                  -1.5,.85,.95,3,.83,.96) for n in (40,10)]

    def test_same_market_can_qualify_even_if_legacy_chose_the_other(self):
        with patch('src.analysis.recommender.market_candidates',return_value=[self.t,self.h]):
            rules, targets = matched_rule_candidates(self.cfg,[self.t],[self.ai],{}, {'cup':self.snaps},self.now)
        self.assertEqual(rules,[self.h]);self.assertEqual(targets,{'key':{'market':'handicap','line':-1.5}})
        report=build_joint_report(self.cfg,rules,combine_ai_reviews([self.ai],[self.ai]),{'cup':self.snaps},now=self.now)
        self.assertEqual(report['matches'][0]['status'],'recommend')

    def test_watch_conflict_or_opposing_vote_never_promoted(self):
        for h in [replace(self.h,confidence='watch'),replace(self.h,side='home'),replace(self.h,signals={'conflict': True})]:
            with patch('src.analysis.recommender.market_candidates',return_value=[self.t,h]):
                rules,targets=matched_rule_candidates(self.cfg,[self.t],[self.ai],{}, {'cup':self.snaps},self.now)
            self.assertEqual(rules,[self.t]);self.assertFalse(targets)
        opp=replace(self.ai,signals={'models': {'b': {'market':'handicap','side':'home','line':-1.5}}})
        self.assertFalse(matched_rule_candidates(self.cfg,[self.h],[opp],{}, {'cup':self.snaps},self.now)[1])

    def test_review_budget_prioritizes_exact_market_without_revealing_direction(self):
        early=replace(self.snaps[-1],fixture_key='earlier',kickoff=(self.now+timedelta(hours=1)).isoformat())
        matches=_collect_matches(self.cfg,{}, {'cup':[early,*self.snaps]},dict(max_matches=1),
                                 targets={'key':{'market':'handicap','line':-1.5}})
        self.assertEqual(matches[0]['ctx']['fixture'],'key')
        self.assertEqual(matches[0]['ctx']['review_target'],{'market':'handicap','line':-1.5})
        choices=[dict(fixture='key',market='totals',side='over',line=3,confidence='strong',score=80,reason='A')]
        self.assertFalse(_answers(json.dumps(choices),matches)[0])
        # Still free to disagree on the exact target, or abstain.
        choices[0].update(market='handicap',side='home',line=-1.5)
        self.assertEqual(_answers(json.dumps(choices),matches)[0]['key']['side'],'home')
        choices[0].update(market='pass')
        self.assertEqual(_answers(json.dumps(choices),matches)[1],{'key':'A'})
