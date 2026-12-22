from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from src.adapters.expanded_espn import ExpandedESPN
from src.main import _client_of
from src.models import Competition


class ExpandedESPNTest(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 22, 14, tzinfo=timezone.utc)
        self.c = Competition('belgium', 'Belgian Pro League', 'league', source='espn_header')
        self.client = ExpandedESPN(self.now)

    def event(self, status='pre', phase='STATUS_SCHEDULED', delta=1, prices=True):
        e = {'status': status, 'date': (self.now + timedelta(hours=delta)).isoformat(),
             'fullStatus': {'type': {'name': phase}}, 'competitors': [
                 {'homeAway': 'away', 'displayName': 'Away FC', 'score': '1'},
                 {'homeAway': 'home', 'displayName': 'Home FC', 'score': '2'}]}
        if prices:
            e['odds'] = {'provider': {'id': '100'},
                'pointSpread': {'home': {'close': {'line': '-0.75', 'odds': '-125'}},
                                'away': {'close': {'line': '+0.75', 'odds': '+110'}}},
                'total': {'over': {'close': {'line': 'o2.5', 'odds': '-110'}},
                          'under': {'close': {'line': 'u2.5', 'odds': 'EVEN'}}}}
        return e

    def test_schedule_and_odds_share_fixture_key_and_keep_two_sided_prices(self):
        events = [self.event(), self.event(delta=2, prices=False), self.event(phase='STATUS_POSTPONED', delta=3)]
        events[1]['competitors'][0]['displayName'] = 'Other FC'
        with patch.object(self.client, '_events', return_value=events) as get:
            fixtures = self.client.fetch_upcoming(self.c, 7)
            odds = self.client.fetch_odds(self.c)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(len(fixtures), 2)
        self.assertEqual(len(odds), 1)
        snap = odds[0]
        self.assertEqual(snap.fixture_key, fixtures[0].key)
        self.assertEqual((snap.home, snap.away), ('Home FC', 'Away FC'))
        self.assertEqual((snap.handicap_line, snap.handicap_home, snap.handicap_away), (-.75, .8, 1.1))
        self.assertEqual((snap.total_line, snap.over, snap.under), (2.5, .909091, 1.0))
        self.assertEqual(snap.ts, self.now.isoformat())

    def test_invalid_lines_are_not_treated_as_valid_markets(self):
        event = self.event()
        event['odds']['pointSpread']['away']['close']['line'] = '+1.25'
        del event['odds']['total']['under']['close']['odds']
        with patch.object(self.client, '_events', return_value=[event]):
            self.assertEqual(len(self.client.fetch_upcoming(self.c, 7)), 1)
            self.assertEqual(self.client.fetch_odds(self.c), [])

    def test_results_settle_only_completed_matches(self):
        final = self.event(status='post', phase='STATUS_FULL_TIME', delta=-3)
        abandoned = self.event(status='post', phase='STATUS_ABANDONED', delta=-3)
        with patch.object(self.client, '_events', return_value=[final, abandoned]):
            rows = self.client.fetch_results(self.c, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].home_goals, rows[0].away_goals), (2,1))
        self.assertEqual(rows[0].handicap_line, -.75)

    def test_league_override_keeps_legacy_football_source(self):
        base = object()
        clients = {'football': {'odds': base}, 'espn_header': {'odds': self.client}}
        select = _client_of(clients, 'odds')
        self.assertIs(select(self.c), self.client)
        self.assertIs(select(Competition('epl', 'Premier League', 'league')), base)
