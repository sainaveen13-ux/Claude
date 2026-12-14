import json, os, sys, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pytest
import ig_reels as ig


def make_home(tmp_path, jobs=1):
    s = tmp_path / "secrets"; s.mkdir()
    (s / "instagram_token.txt").write_text("TOKEN123")
    a = tmp_path / "distribution" / "ig" / "approved"; a.mkdir(parents=True)
    v = tmp_path / "v.mp4"; v.write_bytes(b"x" * 10)
    for i in range(jobs):
        (a / f"j{i}.json").write_text(json.dumps({"video": str(v), "caption": "hi"}))
    return str(tmp_path)


class Fake:
    def __init__(self): self.calls = []
    def __call__(self, method, url, params=None, headers=None, body=None):
        self.calls.append((method, url, params, headers))
        if url.endswith("/me"): return {"user_id": "99", "username": "rupayafiles", "account_type": "BUSINESS"}
        if url.endswith("/media"): return {"id": "C1"}
        if "rupload" in url: return {"success": True}
        if url.endswith("/C1"): return {"status_code": "FINISHED"}
        if url.endswith("/media_publish"): return {"id": "M1"}
        if url.endswith("/M1"): return {"permalink": "https://instagram.com/reel/abc"}
        raise AssertionError(url)


def test_publish_flow_moves_job_and_logs(tmp_path, monkeypatch):
    home = make_home(tmp_path); f = Fake(); monkeypatch.setattr(ig, "_http", f)
    out = ig.run_queue(home, now=time.time(), sleep=lambda s: None)
    assert out == "posted https://instagram.com/reel/abc"
    assert (tmp_path / "distribution" / "ig" / "done" / "j0.json").exists()
    media = [c for c in f.calls if c[1].endswith("/media")][0]
    assert media[2]["media_type"] == "REELS" and media[2]["upload_type"] == "resumable"
    up = [c for c in f.calls if "rupload" in c[1]][0]
    assert up[3]["Authorization"] == "OAuth TOKEN123" and up[3]["file_size"] == "10"


def test_dry_run_creates_nothing(tmp_path, monkeypatch):
    home = make_home(tmp_path); f = Fake(); monkeypatch.setattr(ig, "_http", f)
    out = ig.run_queue(home, dry_run=True)
    assert "dry run ok for @rupayafiles" in out
    assert all(c[0] == "GET" for c in f.calls)
    assert (tmp_path / "distribution" / "ig" / "approved" / "j0.json").exists()


def test_failure_parks_job_and_stops(tmp_path, monkeypatch):
    home = make_home(tmp_path)
    def boom(*a, **k):
        if a[1].endswith("/me"): return {"user_id": "99", "username": "x"}
        raise ig.IGError("nope")
    monkeypatch.setattr(ig, "_http", boom)
    assert ig.run_queue(home, sleep=lambda s: None).startswith("failed")
    assert (tmp_path / "distribution" / "ig" / "failed" / "j0.json").exists()


def test_daily_cap_and_gap():
    now = 1_000_000
    rows = [{"status": "posted", "ts": now - 100}]
    assert ig.can_post_now(rows, now) == (False, "too soon after the last post")
    rows = [{"status": "posted", "ts": now - 3600 * i - 4000} for i in range(3)]
    assert ig.can_post_now(rows, now) == (False, "daily cap reached")
    assert ig.can_post_now([], now)[0]


def test_refresh_only_when_old(tmp_path, monkeypatch):
    s = tmp_path; (s / "instagram_token.txt").write_text("OLD")
    monkeypatch.setattr(ig, "_http", lambda *a, **k: {"access_token": "NEW"})
    assert ig.refresh_if_needed(str(s)) is False
    assert ig.refresh_if_needed(str(s), now=time.time() + 40 * 86400) is True
    assert (s / "instagram_token.txt").read_text() == "NEW"


def test_ig_daily_only_calls_functions_that_exist():
    """13 Dec 2026: ig_daily called ig.run, which does not exist, and the daily RF Reel stopped."""
    import re, importlib
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(here, "ig_daily.py"), encoding="utf-8").read()
    ig_mod = importlib.import_module("ig_reels")
    names = set(re.findall(r"\big\.([A-Za-z_]\w*)", src)) - {"json"}
    missing = [n for n in names if not hasattr(ig_mod, n)]
    assert not missing, missing
