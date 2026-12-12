"""Publish Reels to Instagram via the Instagram API with Instagram Login.

Standard library only. One channel per secrets folder (instagram_token.txt).
Queue mode: pending/ (waits for approval) -> approved/ (publish) -> done/ or failed/.
Never prints the token. Dry run creates nothing on Instagram.
"""
import argparse, contextlib, json, os, secrets as _random, shutil, subprocess, sys, time
import urllib.error, urllib.parse, urllib.request

API_VERSION = os.environ.get("IG_API_VERSION", "v27.0")
GRAPH = "https://graph.instagram.com"
RUPLOAD = "https://rupload.facebook.com/ig-api-upload"
MAX_PER_DAY = 3
MIN_GAP_S = 30 * 60
REFRESH_AFTER_DAYS = 30


class IGError(RuntimeError):
    pass


# A Facebook-login (system user) token talks to graph.facebook.com, has a fixed IG user id and never needs a refresh.
FB = {}  # filled from distribution/ig_config.json


def load_config(home):
    global GRAPH, API_VERSION
    p = os.path.join(home, "distribution", "ig_config.json")
    if not os.path.exists(p):
        return
    with open(p, encoding="utf-8") as f:
        cfg = json.load(f)
    if cfg.get("ig_user_id"):
        FB.update(ig_user_id=str(cfg["ig_user_id"]))
        GRAPH = cfg["graph"]
        API_VERSION = cfg["api_version"]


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
    if FB:
        return False  # system-user tokens do not expire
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
    if FB:
        r = _http("GET", f"{GRAPH}/{API_VERSION}/{FB['ig_user_id']}", {"fields": "username", "access_token": token})
        return FB["ig_user_id"], r.get("username"), "BUSINESS via Facebook login"
    r = _http("GET", f"{GRAPH}/{API_VERSION}/me",
              {"fields": "user_id,username,account_type", "access_token": token})
    return r.get("user_id") or r.get("id"), r.get("username"), r.get("account_type")


def create_container(token, ig_id, caption, video_url=None, thumb_offset=None):
    p = {"media_type": "REELS", "caption": caption, "share_to_feed": "true",
         "access_token": token}
    if thumb_offset is not None:
        p["thumb_offset"] = str(int(thumb_offset))  # cover frame, in milliseconds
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


def publish_reel(token, ig_id, video_path, caption, video_url=None, sleep=time.sleep, thumb_offset=None):
    cid = create_container(token, ig_id, caption, video_url, thumb_offset)
    if not video_url:
        upload_file(token, cid, video_path)
    wait_finished(token, cid, sleep=sleep)
    media_id = _http("POST", f"{GRAPH}/{API_VERSION}/{ig_id}/media_publish",
                     {"creation_id": cid, "access_token": token})["id"]
    link = _http("GET", f"{GRAPH}/{API_VERSION}/{media_id}",
                 {"fields": "permalink", "access_token": token}).get("permalink")
    return media_id, link


# ---- temporary public link ------------------------------------------------
# Instagram Login cannot take a file upload: Instagram downloads the video from a public HTTPS address. The one MP4
# is copied to the channel's own Drive under a random name, shared by link, and deleted again right after.

def _rclone(home, *args):
    conf = os.path.join(home, "secrets", "rclone.conf")
    r = subprocess.run(["rclone", "--config", conf, *args], capture_output=True, text=True, timeout=600)
    if r.returncode:
        raise IGError(f"rclone {args[0]} failed: {r.stderr.strip()[-200:]}")
    return r.stdout.strip()


def drive_remote(home):
    """'name:' of the channel's Drive remote, from distribution/ig_config.json; None if not set up."""
    p = os.path.join(home, "distribution", "ig_config.json")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return json.load(f).get("drive_remote")


@contextlib.contextmanager
def temp_public_url(home, path):
    remote = drive_remote(home)
    if not remote:
        raise IGError("no drive_remote in distribution/ig_config.json")
    dest = f"{remote}_ig_temp/{_random.token_urlsafe(24)}.mp4"
    _rclone(home, "copyto", path, dest)
    try:
        link = _rclone(home, "link", dest)
        file_id = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("id", [None])[0]
        if not file_id:
            raise IGError("Drive link has no file id")
        url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"
        with urllib.request.urlopen(url, timeout=120) as r:  # fail before Instagram does
            size = int(r.headers.get("Content-Length") or 0)
        if size != os.path.getsize(path):
            raise IGError(f"public link serves {size} bytes, file has {os.path.getsize(path)}")
        yield url
    finally:  # permanent delete of our own temporary copy: the link dies with it
        _rclone(home, "deletefile", dest, "--drive-use-trash=false")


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
    load_config(home)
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
        hosted = (temp_public_url(home, job["video"]) if not job.get("video_url") and drive_remote(home)
                  else contextlib.nullcontext(job.get("video_url")))
        with hosted as video_url:  # the temporary link lives only until Instagram has the video
            media_id, link = publish_reel(token, ig_id, job["video"], job["caption"], video_url, sleep=sleep,
                                          thumb_offset=job.get("thumb_offset"))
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
    load_config(a.home)
    if a.check:
        ig_id, user, kind = whoami(read_token(os.path.join(a.home, "secrets")))
        print(f"token ok for @{user} ({kind})")
        return 0
    print(run_queue(a.home, dry_run=a.dry_run))
    return 0


if __name__ == "__main__":
    sys.exit(main())
