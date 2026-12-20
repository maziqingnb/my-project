from datetime import datetime, timedelta, timezone
from unittest import TestCase
from src.hourly import should_run


class HourlyGuard(TestCase):
    def setUp(self):
        self.slot = datetime(2026, 12, 21, 0, 17, tzinfo=timezone.utc)
        self.old = (self.slot - timedelta(hours=2)).isoformat()

    def test_schedule_and_fallback(self):
        self.assertTrue(should_run('schedule', self.old, self.slot))
        self.assertFalse(should_run('workflow_run', self.old, self.slot + timedelta(minutes=7)))
        self.assertTrue(should_run('workflow_run', self.old, self.slot + timedelta(minutes=8)))
        self.assertTrue(should_run('workflow_run', self.old, self.slot - timedelta(minutes=15)))

    def test_duplicates_and_manual(self):
        fresh = (self.slot + timedelta(minutes=10)).isoformat()
        for event in ('workflow_run', 'schedule'):
            self.assertFalse(should_run(event, fresh, self.slot + timedelta(minutes=58)))
            self.assertFalse(should_run(event, self.slot.isoformat(), self.slot + timedelta(minutes=59)))
            self.assertFalse(should_run(event, (self.slot - timedelta(minutes=4)).isoformat(),
                                        self.slot + timedelta(minutes=9)))
        self.assertTrue(should_run('workflow_dispatch', fresh, self.slot + timedelta(minutes=11)))
        self.assertFalse(should_run('push', self.old, self.slot))

    def test_missing_and_future_timestamps(self):
        for stamp in (None, '', 'not-a-date', '2030-01-01T10:00:00Z'):
            self.assertTrue(should_run('schedule', stamp, self.slot))
