"""Physics Chain: one Instagram Reel a day (Naveen, 30 Dec 2026, card "One Reel a day"). Standard library only.

Takes the next unused item of queue.json whose Short is public on YouTube (the "done" list of state.json), and posts it
from its public link. Never the same one twice, never two on one IST day, counting Reels posted by hand too.
If Instagram refuses, HALT.txt is written and nothing more is posted until a person removes it. No refused step is retried.

  python reel_daily.py --home C:\\PhysicsChain            post today's Reel
  python reel_daily.py --home C:\\PhysicsChain --test     upload the next one as an unpublished container, never publish
  python reel_daily.py --home C:\\PhysicsChain --status   what is next and how many are left
"""
import argparse, json, re, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

GRAPH, USER = "https://graph.facebook.com/v21.0", "17841456661492196"
IST = timezone(timedelta(hours=5, minutes=30))


class Refused(Exception):
    """Instagram answered with an error."""


class Offline(Exception):
    """No answer at all (network)."""


def call(method, path, params, token):
    data = urllib.parse.urlencode({**params, "access_token": token})
    url = f"{GRAPH}/{path}"
    req = urllib.request.Request(url if method == "POST" else f"{url}?{data}", data=data.encode() if method == "POST" else None, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace").replace(token, "***")
        if e.code >= 500 and '"error"' not in body:
            raise Offline(f"HTTP {e.code}") from None
        raise Refused(f"HTTP {e.code} {body[:400]}") from None
    except (OSError, ValueError) as e:
        raise Offline(type(e).__name__) from None


class Job:
    def __init__(self, home, now=None, sleep=time.sleep, api=call):
        self.home, self.dir = Path(home), Path(home) / "distribution" / "ig"
        self.now, self.sleep, self._api = now or datetime.now(IST), sleep, api
        self.log_file, self.halt_file = self.dir / "ig_log.jsonl", self.dir / "HALT.txt"

    def api(self, method, path, **params):
        return self._api(method, path, params, (self.home / "secrets" / "instagram_token.txt").read_text(encoding="utf-8-sig").strip())

    def rows(self):
        if not self.log_file.exists():
            return []
        return [json.loads(x) for x in self.log_file.read_text(encoding="utf-8").splitlines() if x.strip()]

    def log(self, **row):
        with open(self.log_file, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": datetime.now(IST).isoformat(timespec="seconds"), "day": self.now.strftime("%Y-%m-%d"), **row}, ensure_ascii=False) + "\n")

    def halt(self, why):
        self.halt_file.write_text(why[:600], encoding="utf-8")
        print("HALTED:", why[:600])
        return 2

    def left(self, live):
        """Unused, public items, in order. An item whose first caption line is already on the page counts as used."""
        used = {r["key"] for r in self.rows() if r.get("what") in ("publishing", "posted")}
        on_page = {(m.get("caption") or "").split("\n")[0].strip().lower() for m in live}
        done = json.loads((self.home / "state.json").read_text(encoding="utf-8-sig")).get("done") or []
        titles = [str(v.get("title", "")).lower() for v in done]
        queue = json.loads((self.dir / "queue.json").read_text(encoding="utf-8"))
        return [q for q in queue if q["key"] not in used and q["caption"].split("\n")[0].strip().lower() not in on_page
                and any(re.search(r"\b" + re.escape(q["title_has"]) + r"\b", t) for t in titles)]

    def live(self):
        return self.api("GET", f"{USER}/media", fields="id,caption,timestamp,permalink", limit=50).get("data", [])

    def container(self, item):
        cid = self.api("POST", f"{USER}/media", media_type="REELS", share_to_feed="true", video_url=item["video_url"], cover_url=item["cover_url"], caption=item["caption"])["id"]
        for _ in range(20):
            s = self.api("GET", cid, fields="status_code,status")
            if s.get("status_code") == "FINISHED":
                return cid
            if s.get("status_code") in ("ERROR", "EXPIRED"):
                raise Refused(f"video not accepted: {s.get('status')}")
            self.sleep(15)
        raise Refused("video still processing after 5 minutes")

    def run(self, mode="post"):
        if self.halt_file.exists() and mode == "post":
            print("Paused, HALT.txt is there:", self.halt_file.read_text(encoding="utf-8"))
            return 2
        item = None
        try:
            live = self.live()
            today = self.now.strftime("%Y-%m-%d")
            posted_today = any(datetime.strptime(m["timestamp"], "%Y-%m-%dT%H:%M:%S%z").astimezone(IST).strftime("%Y-%m-%d") == today for m in live)
            left = self.left(live)
            print(f"{len(left)} left: {', '.join(q['key'] for q in left)}")
            if mode == "status":
                return 0
            if not left:
                self.log(what="empty")
                print("Nothing left to post")
                return 3
            item = left[0]
            if mode == "test":
                print("TEST container", self.container(item), "FINISHED, not published:", item["key"])
                return 0
            if posted_today or any(r["day"] == today and r.get("what") in ("publishing", "posted") for r in self.rows()):
                print("Already posted today")
                return 0
            cid = self.container(item)
        except Offline as e:
            self.log(what="offline", why=str(e))  # nothing was published; the next run tries again
            print("No connection, nothing posted:", e)
            return 1
        except Refused as e:
            self.log(what="refused", key=item and item["key"], why=str(e))
            return self.halt(f"Instagram refused{' ' + item['key'] if item else ''}: {e}")
        self.log(what="publishing", key=item["key"], container=cid)  # from here on the item counts as used, whatever happens
        try:
            mid = self.api("POST", f"{USER}/media_publish", creation_id=cid)["id"]
        except (Refused, Offline) as e:
            self.log(what="refused", key=item["key"], why=str(e))
            return self.halt(f"Publishing {item['key']} did not succeed: {e}. Check the page before posting again.")
        try:
            link = self.api("GET", mid, fields="permalink").get("permalink")
        except (Refused, Offline):
            link = None
        self.log(what="posted", key=item["key"], media_id=mid, permalink=link)
        print("POSTED", item["key"], link)
        return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--home", required=True)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--test", action="store_true")
    g.add_argument("--status", action="store_true")
    a = p.parse_args()
    sys.exit(Job(a.home).run("test" if a.test else "status" if a.status else "post"))
