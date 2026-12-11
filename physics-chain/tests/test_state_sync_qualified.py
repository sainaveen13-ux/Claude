import datetime as dt, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import pc_state_sync as s
NOW = dt.datetime(2026, 12, 11, tzinfo=dt.timezone.utc)
def r(kind, views, days):
    return dict(kind=kind, views=views, published_at=(NOW - dt.timedelta(days=days)).isoformat().replace("+00:00", "Z"))

def test_shorts_views_90d_counts_only_recent_public_shorts():
    q = s.qualified([r("Short", 4000, 5), r("Short", 600, 2), r("Short", 9999, 120)], NOW)
    assert q["shorts_views_90d"] == 4600 and q["watch_hours_365d"] == 0

def test_hours_unknown_when_long_public_without_analytics():
    q = s.qualified([r("Long", 10, 1), r("Short", 5, 1)], NOW)
    assert q["watch_hours_365d"] is None and q["shorts_views_90d"] == 5

def test_analytics_wins():
    q = s.qualified([r("Long", 10, 1)], NOW, dict(hours=3.5, shorts_views=7))
    assert q["watch_hours_365d"] == 3.5 and q["shorts_views_90d"] == 7
