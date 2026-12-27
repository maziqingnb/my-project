from datetime import datetime, timedelta, timezone
from unittest import TestCase
from types import SimpleNamespace
from src.analysis.features import market_snaps
from src.analysis.llm import _merge
from src.analysis.joint import _quote_history
from src.models import OddsSnapshot

class SnapshotConsistency(TestCase):
    def test_model_line_and_chart_must_match_source(self):
        now = datetime(2026,12,27,11,tzinfo=timezone.utc)
        kickoff=(now+timedelta(hours=1)).isoformat()
        def quote(book, minute, total, over=.85, under=.95):
            return OddsSnapshot('k','x','A','B',kickoff,book,(now+timedelta(minutes=minute)).isoformat(),
                                total_line=total,over=over,under=under)
        quotes=[quote('pinnacle',-15,2.5),quote('pinnacle',-5,2.5),quote('other',0,3),quote('pinnacle',0,3,None)]
        self.assertEqual(market_snaps(quotes,'totals')[-1].total_line,2.5)
        q=_quote_history(quotes,'totals',now)
        self.assertEqual((q['bookmaker'],q['last'][0]),('pinnacle',2.5))
        m={'comp':SimpleNamespace(key='x',sport='football'),'snaps':quotes,'ctx':{'fixture':'k'}}
        a={'market':'totals','side':'over','line':2.5,'score':80,'confidence':'strong'}
        r,=_merge({}, {}, [m], {'k':[('a',a),('b',{**a,'line':3})]}, 2)
        self.assertEqual((r.line,r.confidence),(2.5,'watch'))
        self.assertTrue(all(x['bookmaker']=='pinnacle' for x in r.history))
        self.assertTrue(all(x['total_line']==2.5 for x in r.history))
        self.assertEqual(_merge({}, {}, [m], {'k':[('b',{**a,'line':3})]}, 1),[])
