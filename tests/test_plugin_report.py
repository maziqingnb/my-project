from datetime import datetime, timedelta, timezone
from unittest import TestCase, mock

from src.plugin_report import fetch_csv, parse_games, evaluate


class PluginReportTests(TestCase):
    def test_real_packages_use_historical_complete_prices_and_time_holdout(self):
        now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        rows = ["Div,Date,Time,HomeTeam,AwayTeam,FTR,B365H,B365D,B365A"]
        for i in range(120):
            day = (now - timedelta(days=120-i)).strftime("%d/%m/%Y")
            result, odds = (("H", "1.60,3.80,5.10"), ("D", "2.20,3.20,3.60"),
                            ("A", "4.20,3.50,1.82"))[i % 3]
            rows.append(f"P1,{day},15:00,Team A,Team B,{result},{odds}")
        rows.append("P1,19/12/2026,16:30,Missing Price,Team D,H,,3.20,3.40")
        rows.append("P1,22/12/2026,16:30,Same Day,Team D,H,1.50,3.20,5.00")
        data = "\n".join(rows).encode()
        with mock.patch("requests.get", side_effect=AssertionError("parser unexpectedly made an HTTP request")):
            games = parse_games(data, "POR-Primeira Liga", "P1", "2627")
        report = evaluate(games, now)
        self.assertEqual(report["finished_matches"], 121)
        self.assertEqual(report["valid_1x2"], 120)
        self.assertEqual(report["model"], "evaluated")
        self.assertEqual(report["train"], 90)
        self.assertEqual(report["test"], 30)
        self.assertAlmostEqual(sum(report["latest"]["shin"]), 1, places=4)
        self.assertNotIn("Missing Price", report["latest"]["game"])
        self.assertLess(report["latest"]["date"], now.date().isoformat())

    def test_reject_other_hosts_and_non_csv_content(self):
        csv_path = "/mmz4281/2627/P1.csv"
        with self.assertRaises(ValueError):
            fetch_csv("https://www.example.com" + csv_path, csv_path)
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.status_code = 200
        response.iter_content.return_value = [b"<html>temporary error</html>"]
        with mock.patch("requests.get", return_value=response) as request:
            with self.assertRaises(ValueError):
                fetch_csv("https://football-data.co.uk" + csv_path, csv_path)
            self.assertIs(request.call_args.kwargs["allow_redirects"], False)
