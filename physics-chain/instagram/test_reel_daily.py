import json
from datetime import datetime
import make_queue, reel_daily as rd

NOW = datetime(2026, 12, 31, 21, 0, tzinfo=rd.IST)


def make(tmp_path, live=(), fail=None, now=NOW, titles=("Fold a paper 30 times and it reaches space", "Day 1: crush a car", "Every bounce goes twice as high")):
    d = tmp_path / "distribution" / "ig"
    d.mkdir(parents=True, exist_ok=True)
    (tmp_path / "secrets").mkdir(exist_ok=True)
    (tmp_path / "secrets" / "instagram_token.txt").write_text("TOK")
    (tmp_path / "state.json").write_text(json.dumps({"done": [{"title": t} for t in titles]}))
    (d / "queue.json").write_text(json.dumps([{"key": k, "title_has": t, "caption": c, "video_url": "v", "cover_url": "c"} for k, t, _, c in make_queue.ITEMS]))
    calls = []

    def api(method, path, params, token):
        name = path.split("/")[-1]
        calls.append((method, name))
        if fail and fail[0] == (method, name):
            raise fail[1]
        if (method, name) == ("GET", "media"):
            return {"data": list(live)}
        return {"id": name + "1", "status_code": "FINISHED", "permalink": "https://i/r"}
    return rd.Job(tmp_path, now=now, sleep=lambda s: None, api=api), calls


def test_one_a_day_and_never_twice(tmp_path):
    j, calls = make(tmp_path)
    assert j.run() == 0 and ("POST", "media_publish") in calls
    j, calls = make(tmp_path)
    assert j.run() == 0 and not any(m == "POST" for m, _ in calls)
    j, _ = make(tmp_path, now=NOW.replace(year=2027, month=1, day=1))
    assert j.run() == 0
    assert [r["key"] for r in j.rows() if r["what"] == "posted"] == ["paper", "car"]


def test_hand_posted_reel_counts(tmp_path):
    m = {"caption": make_queue.ITEMS[0][3], "timestamp": "2026-12-30T10:00:00+0000"}
    j, _ = make(tmp_path, live=[m])
    assert j.left([m])[0]["key"] == "car"
    j, calls = make(tmp_path, live=[dict(m, timestamp="2026-12-31T01:00:00+0000")])
    assert j.run() == 0 and not any(x == "POST" for x, _ in calls)


def test_only_public_shorts(tmp_path):
    j, _ = make(tmp_path, titles=("Every bounce goes twice as high", "A house of cards", "Scars"))
    assert [q["key"] for q in j.left([])] == ["bounce", "house"]


def test_refusal_stops_for_good(tmp_path):
    for step in ("media", "media_publish"):
        home = tmp_path / step
        home.mkdir()
        j, _ = make(home, fail=(("POST", step), rd.Refused("Fatal")))
        assert j.run() == 2 and j.halt_file.exists()
        j, calls = make(home)
        assert j.run() == 2 and not calls


def test_no_network_before_publish_does_not_halt_but_during_publish_does(tmp_path):
    j, _ = make(tmp_path, fail=(("POST", "media"), rd.Offline("x")))
    assert j.run() == 1 and not j.halt_file.exists() and j.left([])[0]["key"] == "paper"
    j, _ = make(tmp_path, fail=(("POST", "media_publish"), rd.Offline("x")))
    assert j.run() == 2 and j.halt_file.exists() and j.left([])[0]["key"] == "car"


def test_test_mode_never_publishes(tmp_path):
    j, calls = make(tmp_path)
    assert j.run("test") == 0 and ("POST", "media") in calls and ("POST", "media_publish") not in calls and not j.rows()


def test_queue_texts():
    tags = [t for _, _, t, _ in make_queue.ITEMS]
    assert "dd" not in "".join(tags) and len({i[0] for i in make_queue.ITEMS}) == 12
    assert all("3D animation" in i[3] and "subscribe" not in i[3].lower() for i in make_queue.ITEMS)
