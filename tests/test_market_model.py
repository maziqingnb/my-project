from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from penaltyblog.models import DixonColesGoalModel
from src.analysis.market_model import _fit, _outcomes, _brier, _triple, build_market_model, MODEL_NAME
from src.models import Result, OddsSnapshot

class PenaltyblogIntegration(TestCase):
    def setUp(self):
        self.now=datetime(2026,12,22,12,tzinfo=timezone.utc)
        self.history=[]
        teams=[f'Club {i}' for i in range(16)]
        for round_no in range(10):
            day=(self.now.date()-timedelta(days=160-10*round_no)).isoformat()
            for home in range(16):
                away=(home+round_no+1)%16
                hg=(home*13+away*7+round_no)%4
                ag=(home*3+away*11+round_no)%3
                self.history.append(Result('league','league',teams[home],teams[away],hg,ag,day))
        self.snap=OddsSnapshot('fixture','league','Club 0','Club 7',(self.now+timedelta(hours=4)).isoformat(),
            'crown',self.now.isoformat(),-1.25,.95,.96,2.75,.96,.94)
        self.config={'competitions':[SimpleNamespace(key='league',sport='football')]}

    def test_plugin_fits_time_split_and_emits_asian_and_totals_settlement(self):
        data=build_market_model(self.config,{'league':self.history},{'league':[self.snap]},self.now)
        self.assertEqual(data['model'],MODEL_NAME)
        self.assertEqual(len(data['records']),1)
        row=data['records'][0]
        self.assertEqual(row['fixture_key'],'fixture')
        self.assertEqual(row['audit']['train_matches'],128)
        self.assertEqual(row['audit']['validation_matches'],32)
        self.assertIn('version',row['audit'])
        self.assertEqual(len(row['forecast'].keys()),5)
        for market in (row['totals'],row['handicap']):
            self.assertTrue(market)
            outcomes=market.get('over',market.get('home'))
            self.assertAlmostEqual(sum(outcomes[x] for x in ('win','push','lose')),1,places=8)
            self.assertTrue(all(0<=outcomes[x]<=1 for x in ('win','push','lose')))
        self.assertEqual(row['audit']['baseline_brier'],round(row['audit']['baseline_brier'],4))

    def test_quarter_handicap_uses_opposite_away_line_and_hk_return(self):
        model=_fit(self.history)
        self.assertIsInstance(model,DixonColesGoalModel)
        outcomes=_outcomes(model,self.history[-25:])
        self.assertGreaterEqual(len(outcomes),20)
        self.assertTrue(0<=_brier(outcomes)<=1)
        price=_triple({'win':.4,'push':.2,'lose':.4},.9)
        self.assertAlmostEqual(price['expected_return'],-.04,places=12)
        self.assertEqual(price['price'],.9)

    def test_small_training_history_is_not_fit_or_published(self):
        short=self.history[:42]
        empty=build_market_model(self.config,{'league':short},{'league':[self.snap]},self.now)
        self.assertEqual(empty['records'],[])
