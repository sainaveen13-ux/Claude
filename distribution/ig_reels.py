"""Publish Reels to Instagram via the Instagram API with Instagram Login.

Standard library only. One channel per secrets folder (instagram_token.txt).
Queue mode: pending/ (waits for approval) -> approved/ (publish) -> done/ or failed/.
Never prints the token. Dry run creates nothing on Instagram.
"""
import argparse, json, os, shutil, sys, time
import urllib.error, urllib.parse, urllib.request

API_VERSION = os.environ.get("IG_API_VERSION", "v27.0")
GRAPH = "https://graph.instagram.com"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload"
MAX_PER_DAY = 3
MIN_GAP_S = 30 * 60
REFRESH_AFTER_DAYS = 30


class IGError(RuntimeError):
    pass


def _http(method, url, params=None, headers=None, body=None):
    """Return parsed JSON. Raises IGError with the API message, token masked."""
    data = body
    if params is not None:
        data = urllib.parse.urlencode(params).encode()
    if method == "GET" and params:
        url += "?" + data.decode()
        data = None
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        for k in ("access_token",):
            if params and k in params:
                raw = raw.replace(str(params[k]), "***")
        raise IGError(f"HTTP {e.code} {method} {url.split('?')[0]}: {raw[:400]}")


def read_token(secrets_dir):
    with open(os.path.join(secrets_dir, "instagram_token.txt"), encoding="utf-8") as f:
        return f.read().strip()


def refresh_if_needed(secrets_dir, now=None):
    """Refresh the 60-day token once it is 30+ days old. Returns True if refreshed."""
    path = os.path.join(secrets_dir, "instagram_token.txt")
    age = ((now or time.time()) - os.path.getmtime(path)) / 86400
    if age < REFRESH_AFTER_DAYS:
        return False
    tok = read_token(secrets_dir)
    r = _http("GET", f"{GRAPH}/refresh_access_token",
              {"grant_type": "ig_refresh_token", "access_token": tok})
    with open(path, "w", encoding="utf-8") as f:
        f.write(r["access_token"])
    return True


def whoami(token):
    r = _http("GET", f"{GRAPH}/{API_VERSION}/me",
              {"fields": "user_id,username,account_type", "access_token": token})
    return r.get("user_id") or r.get("id"), r.get("username"), r.get("account_type")


def create_container(token, ig_id, caption, video_url=None):
    p = {"media_type": "REELS", "caption": caption, "share_to_feed": "true",
         "access_token": token}
    if video_url:
        p["video_url"] = video_url
    else:
        p["upload_type"] = "resumable"
    return _http("POST", f"{GRAPH}/{API_VERSION}/{ig_id}/media", p)["id"]


def upload_file(token, container_id, path):
    with open(path, "rb") as f:
        blob = f.read()
    r = _http("POST", f"{RUPLOAD}/{API_VERSION}/{container_id}", None,
              {"Authorization": f"OAuth {token}", "offset": "0",
               "file_size": str(len(blob))}, blob)
    if not r.get("success"):
        raise IGError(f"upload failed: {r}")


def wait_finished(token, container_id, tries=10, delay=30, sleep=time.sleep):
    for _ in range(tries):
        r = _http("GET", f"{GRAPH}/{API_VERSION}/{container_id}",
                  {"fields": "status_code", "access_token": token})
        s = r.get("status_code")
        if s == "FINISHED":
            return
        if s in ("ERROR", "EXPIRED"):
            raise IGError(f"container status {s}")
        sleep(delay)
    raise IGError("container not finished in time")


def publish_reel(token, ig_id, video_path, caption, video_url=None, sleep=time.sleep):
    cid = create_container(token, ig_id, caption, video_url)
    if not video_url:
        upload_file(token, cid, video_path)
    wait_finished(token, cid, sleep=sleep)
    media_id = _http("POST", f"{GRAPH}/{API_VERSION}/{ig_id}/media_publish",
                     {"creation_id": cid, "access_token": token})["id"]
    link = _http("GET", f"{GRAPH}/{API_VERSION}/{media_id}",
                 {"fields": "permalink", "access_token": token}).get("permalink")
    return media_id, link


# ---- queue ---------------------------------------------------------------

def _log_rows(dist):
    p = os.path.join(dist, "ig_log.jsonl")
    if not os.path.exists(p):
        return []
    with open(p, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def _log(dist, row):
    with open(os.path.join(dist, "ig_log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")


def can_post_now(rows, now):
    ok = [r for r in rows if r.get("status") == "posted"]
    day = [r for r in ok if now - r["ts"] < 86400]
    if len(day) >= MAX_PER_DAY:
        return False, "daily cap reached"
    if ok and now - max(r["ts"] for r in ok) < MIN_GAP_S:
        return False, "too soon after the last post"
    return True, ""


def run_queue(home, dry_run=False, now=None, sleep=time.sleep):
    """Publish at most one approved job. Returns a short status string."""
    secrets = os.path.join(home, "secrets")
    dist = os.path.join(home, "distribution")
    for d in ("pending", "approved", "done", "failed"):
        os.makedirs(os.path.join(dist, "ig", d), exist_ok=True)
    now = now or time.time()
    approved = os.path.join(dist, "ig", "approved")
    jobs = sorted(f for f in os.listdir(approved) if f.endswith(".json"))
    if not jobs:
        return "nothing approved"
    ok, why = can_post_now(_log_rows(dist), now)
    if not ok:
        return why
    jf = os.path.join(approved, jobs[0])
    with open(jf, encoding="utf-8") as f:
        job = json.load(f)
    token = read_token(secrets)
    if not dry_run:
        refresh_if_needed(secrets, now)
        token = read_token(secrets)
    ig_id, user, _ = whoami(token)
    if dry_run:
        return f"dry run ok for @{user}: would post {job['video']}"
    try:
        media_id, link = publish_reel(token, ig_id, job["video"], job["caption"],
                                      job.get("video_url"), sleep=sleep)
    except Exception as e:  # fail closed: park the job, stop this platform
        _log(dist, {"ts": now, "status": "failed", "job": jobs[0], "error": str(e)[:300]})
        shutil.move(jf, os.path.join(dist, "ig", "failed", jobs[0]))
        return f"failed: {e}"
    _log(dist, {"ts": now, "status": "posted", "job": jobs[0],
                "media_id": media_id, "permalink": link})
    shutil.move(jf, os.path.join(dist, "ig", "done", jobs[0]))
    return f"posted {link}"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True, help="channel engine home, e.g. C:\\YOUTUBE OS\\Rupaya Files")
    ap.add_argument("--check", action="store_true", help="only verify the token, post nothing")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if a.check:
        ig_id, user, kind = whoami(read_token(os.path.join(a.home, "secrets")))
        print(f"token ok for @{user} ({kind})")
        return 0
    print(run_queue(a.home, dry_run=a.dry_run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
