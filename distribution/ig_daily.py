"""One Instagram Reel a day for one channel. Run with the channel's own venv python:

    ig_daily.py --home "C:/YOUTUBE OS/<channel>"            stock, then post at most one Reel
    ig_daily.py --home ... --stock-only                     only make clean copies of the Shorts still on disk
    ig_daily.py --home ... --stats-only                     only read the account's numbers
    ig_daily.py --home ... --dry-run                        pick and caption, post nothing

The engine deletes a Short's file some time after it goes public, so clean copies (no channel name, no end card)
are stocked ahead in distribution/ig/stock. Any publish error writes distribution/ig/HALT.txt and stops posting
until a person deletes that file. Numbers are still read while halted.
"""
import argparse, ctypes, datetime as dt, json, os, re, sqlite3, subprocess, sys, time, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ig_reels as ig  # noqa: E402

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
NOWIN = 0x08000000 if os.name == "nt" else 0
MODELS = ["gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-3.5-flash",
          "gemini-flash-latest", "gemini-3.1-flash-lite"]


def now():
    return dt.datetime.now(IST)


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(path + ".tmp", path)


def log_rows(home):
    try:
        with open(os.path.join(home, "distribution", "ig_log.jsonl"), encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except OSError:
        return []


def add_log(home, row):
    with open(os.path.join(home, "distribution", "ig_log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), **row}, ensure_ascii=False) + "\n")


def meta(home, key):
    con = sqlite3.connect(f"file:{home}/state/engine.db?mode=ro".replace(" ", "%20"), uri=True)
    try:
        r = con.execute("SELECT v FROM meta WHERE k=?", (key,)).fetchone()
    finally:
        con.close()
    if not r:
        return None
    try:
        return json.loads(r[0])
    except ValueError:
        return r[0]


# ---- stock ---------------------------------------------------------------
def transcript(ass):
    try:
        with open(ass, encoding="utf-8-sig") as f:
            lines = [re.sub(r"\{[^}]*\}", "", x.split(",", 9)[9]).strip() for x in f if x.startswith("Dialogue:")]
    except OSError:
        return ""
    out = []
    for x in lines:
        if not out or out[-1] != x:
            out.append(x)
    return " ".join(out)[:1500]


def stock(home, cfg):
    folder = os.path.join(home, "distribution", "ig", "stock")
    os.makedirs(folder, exist_ok=True)
    con = sqlite3.connect(f"file:{home}/state/engine.db?mode=ro".replace(" ", "%20"), uri=True)
    rows = con.execute("SELECT id, data FROM episodes").fetchall()
    con.close()
    made = 0
    for ep, data in rows:
        for key, s in (json.loads(data or "{}").get("shorts") or {}).items():
            if not isinstance(s, dict):
                continue
            vid, src, cut = s.get("video_id"), s.get("path"), s.get("cut_s")
            if not (vid and src and cut and os.path.exists(src)):
                continue
            out = os.path.join(folder, vid + ".mp4")
            if os.path.exists(out) and os.path.exists(out[:-4] + ".json"):
                continue
            n = len(cfg["blank"])
            graph = f"[0:v]split={n + 1}[m]" + "".join(f"[s{i}]" for i in range(n)) + ";"
            last = "m"
            for i, (y, h) in enumerate(cfg["blank"]):  # cover the channel-name strip with a plain strip from y=1700
                graph += f"[s{i}]crop=iw:{h}:0:1700[c{i}];[{last}][c{i}]overlay=0:{y}[o{i}];"
                last = f"o{i}"
            graph += f"[{last}]scale=in_range=auto:out_range=limited,format=yuv420p[v]"
            r = subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", src, "-filter_complex", graph, "-map", "[v]", "-map", "0:a",
                 "-t", f"{float(cut):.2f}", "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-g", "60",
                 "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                 "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-movflags", "+faststart", "-threads", "4", out + ".part.mp4"],
                capture_output=True, text=True, timeout=600, creationflags=NOWIN)
            if r.returncode:
                print("stock failed", vid, r.stderr.strip()[-200:])
                continue
            os.replace(out + ".part.mp4", out)
            write_json(out[:-4] + ".json", {"video_id": vid, "episode": ep, "short": key, "duration_s": float(cut),
                                            "title": s.get("title", ""), "transcript": transcript(src[:-4] + ".ass")})
            made += 1
    print("stocked", made)
    return folder


# ---- pick ----------------------------------------------------------------
def youtube_public(home, ids):
    """{video_id: published datetime} for the ids that are public right now (not unlisted, private or removed)."""
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    cr = Credentials.from_authorized_user_file(os.path.join(home, "secrets", "youtube_token.json"))
    yt = build("youtube", "v3", credentials=cr, cache_discovery=False)  # read only; the token file is not rewritten
    out = {}
    for i in range(0, len(ids), 50):
        for it in yt.videos().list(part="status,snippet", id=",".join(ids[i:i + 50])).execute().get("items", []):
            if it["status"]["privacyStatus"] == "public":
                out[it["id"]] = dt.datetime.fromisoformat(it["snippet"]["publishedAt"].replace("Z", "+00:00"))
    return out


def pick(home, folder):
    used = {r.get("video_id") for r in log_rows(home) if r.get("status") == "posted"}
    for sub in ("done", "failed", "approved"):
        d = os.path.join(home, "distribution", "ig", sub)
        for f in os.listdir(d) if os.path.isdir(d) else []:
            if sub != "failed" and f.endswith(".json"):
                used.add((read_json(os.path.join(d, f), {}).get("source") or {}).get("youtube_video_id"))
    items = [read_json(os.path.join(folder, f), None) for f in os.listdir(folder) if f.endswith(".json")]
    items = {x["video_id"]: x for x in items if x and x["video_id"] not in used}
    if not items:
        return None
    public = youtube_public(home, sorted(items))
    ready = [(t, v) for v, t in public.items() if dt.datetime.now(dt.timezone.utc) - t >= dt.timedelta(minutes=60)]
    return items[max(ready)[1]] if ready else None


# ---- caption -------------------------------------------------------------
BANNED = re.compile(r"\b(guaranteed|best fund|buy now|invest in)\b|https?://", re.I)


def valid_caption(text, cfg):
    lines = [x for x in text.strip().splitlines()]
    tags = re.findall(r"#\w[\w\u0C00-\u0C7F]*", text)
    if not lines or len(lines[0]) > 125 or len(text) > 2200:
        raise ValueError("first line must be at most 125 characters")
    if "Full explanation: link in bio." not in text:
        raise ValueError("missing the line 'Full explanation: link in bio.'")
    if not 3 <= len(tags) <= 5:
        raise ValueError("need 3 to 5 hashtags")
    if BANNED.search(text):
        raise ValueError("contains a link or advice wording")
    if cfg["language"].startswith("Telugu") and not re.search(r"[\u0C00-\u0C7F]", text):
        raise ValueError("must be in Telugu")


def caption(home, cfg, item):
    with open(os.path.join(home, "secrets", "gemini_api_key.txt"), encoding="utf-8-sig") as f:
        key = f.read().split()[0]
    ask = (f"Write an Instagram Reel caption in {cfg['language']} for {cfg['topic_tag_hint']}.\n"
           "Format exactly:\nline 1: a keyword-rich hook, at most 125 characters, no hashtags\n(blank line)\n"
           "2 or 3 short educational lines that use the topic keywords naturally\n(blank line)\n"
           "Full explanation: link in bio.\n(blank line)\n3 to 5 hashtags: 1 broad and 2-3 specific\n"
           "Rules: education only. No advice, no recommendations, no product, app, fund or company names, no links, "
           "no promises of returns, no facts that are not in the script below. Output only the caption; keep the line "
           "'Full explanation: link in bio.' in English.\n"
           f"Title: {item['title'].replace('#Shorts', '').strip()}\nScript: {item['transcript']}")
    body = json.dumps({"contents": [{"parts": [{"text": ask}]}], "generationConfig": {"temperature": 0.6}}).encode()
    problem = "no model answered"
    for model in MODELS:
        try:
            req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                                         data=body, headers={"Content-Type": "application/json", "x-goog-api-key": key})
            with urllib.request.urlopen(req, timeout=120) as r:
                text = json.load(r)["candidates"][0]["content"]["parts"][0]["text"].strip()
            valid_caption(text, cfg)
            return text
        except Exception as e:  # noqa: BLE001 - try the next model
            problem = f"{model}: {str(e)[:150]}"
    raise RuntimeError("caption failed, " + problem)


# ---- numbers -------------------------------------------------------------
def stats(home):
    token = ig.read_token(os.path.join(home, "secrets"))
    base = f"{ig.GRAPH}/{ig.API_VERSION}"
    ig_id = ig.FB.get("ig_user_id") or ig.whoami(token)[0]
    acc = ig._http("GET", f"{base}/{ig_id}", {"fields": "username,followers_count,media_count", "access_token": token})
    media = ig._http("GET", f"{base}/{ig_id}/media", {"fields": "id,like_count,comments_count,permalink,timestamp",
                                                      "limit": "50", "access_token": token}).get("data", [])
    views, reach, seen = 0, 0, 0
    for m in media:
        try:
            r = ig._http("GET", f"{base}/{m['id']}/insights", {"metric": "views,reach", "access_token": token})
            v = {d["name"]: d["values"][0]["value"] for d in r.get("data", [])}
            views, reach, seen = views + v.get("views", 0), reach + v.get("reach", 0), seen + 1
        except Exception:  # noqa: BLE001 - the token may not carry the insights permission
            break
    out = {"at": now().isoformat(timespec="seconds"), "username": acc.get("username"),
           "followers": acc.get("followers_count"), "posts": acc.get("media_count"),
           "likes": sum(m.get("like_count", 0) for m in media), "comments": sum(m.get("comments_count", 0) for m in media),
           "views": views if seen else None, "reach": reach if seen else None,
           "latest": media[0]["permalink"] if media else None, "halted": read_halt(home)}
    write_json(os.path.join(home, "distribution", "ig_stats.json"), out)
    return out


# ---- sheet, alerts -------------------------------------------------------
def sheet_append(home, tab, header, row):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    sid = meta(home, "ledger_sheet_id")
    if not sid:
        raise RuntimeError("no ledger sheet id")
    cr = Credentials.from_authorized_user_file(os.path.join(home, "secrets", "sheets_token.json"))
    if not cr.valid:
        cr.refresh(Request())
    s = build("sheets", "v4", credentials=cr, cache_discovery=False).spreadsheets()
    tabs = [x["properties"]["title"] for x in s.get(spreadsheetId=sid, fields="sheets.properties.title").execute()["sheets"]]
    if tab not in tabs:
        s.batchUpdate(spreadsheetId=sid, body={"requests": [{"addSheet": {"properties": {"title": tab}}}]}).execute()
        row_set = [header, row]
    else:
        row_set = [row]
    s.values().append(spreadsheetId=sid, range=f"'{tab}'!A1", valueInputOption="RAW", body={"values": row_set}).execute()


def read_halt(home):
    try:
        with open(os.path.join(home, "distribution", "ig", "HALT.txt"), encoding="utf-8") as f:
            return f.read().strip() or "halted"
    except OSError:
        return None


def alert(home, title, text):
    print(title, text)
    try:
        with open(os.path.join(home, "secrets", "ntfy_topic.txt"), encoding="utf-8") as f:
            topic = f.read().strip()
        urllib.request.urlopen(urllib.request.Request(f"https://ntfy.sh/{topic}", data=text[:300].encode(),
                                                      method="POST", headers={"Title": title}), timeout=15)
    except Exception:  # noqa: BLE001 - the dashboard shows the halt as well
        pass


def halt(home, why):
    path = os.path.join(home, "distribution", "ig", "HALT.txt")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"{now():%d %b %H:%M} {why[:300]}")
    alert(home, "Instagram posting stopped", why)


def free_mb():
    class M(ctypes.Structure):
        _fields_ = [("n", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [(x, ctypes.c_ulonglong) for x in "abcdefg"]
    m = M(n=ctypes.sizeof(M))
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.b // (1024 * 1024)


def wait_ram():
    end = time.time() + 45 * 60
    while free_mb() < 1000:
        if time.time() > end:
            return False
        time.sleep(120)
    return True


HEAD = ["Date (IST)", "YouTube ID", "Episode", "Media ID", "Reel link", "Status", "Error"]
STAT_HEAD = ["Date (IST)", "Followers", "Posts", "Likes", "Comments", "Views", "Reach"]


def post(home, cfg, folder, dry):
    today = now().date()
    if any(r.get("status") == "posted" and dt.datetime.fromtimestamp(r["ts"], IST).date() == today for r in log_rows(home)):
        return "already posted today"
    if read_halt(home):
        return "halted: " + read_halt(home)
    item = pick(home, folder)
    if not item:
        return "nothing public and unposted to post today"
    text = caption(home, cfg, item)
    video = os.path.abspath(os.path.join(folder, item["video_id"] + ".mp4"))
    job = {"video": video, "caption": text, "thumb_offset": int(item["duration_s"] * 400),
           "source": {"youtube_video_id": item["video_id"], "episode": item["episode"], "short": item["short"]}}
    if dry:
        print(json.dumps(job, ensure_ascii=False, indent=1))
        return "dry run"
    if not wait_ram():
        return "skipped: under 1 GB free memory for 45 minutes"
    approved = os.path.join(home, "distribution", "ig", "approved")
    if os.path.isdir(approved) and os.listdir(approved):
        return "skipped: another job is already waiting in approved"
    name = item["video_id"] + ".json"
    write_json(os.path.join(approved, name), job)
    result = ig.run_queue(home)
    last = next((r for r in reversed(log_rows(home)) if r.get("job") == name), {})
    ok = last.get("status") == "posted"
    if ok:
        add_log(home, {"status": "posted", "video_id": item["video_id"], "media_id": last.get("media_id"),
                       "permalink": last.get("permalink")})
    else:
        halt(home, last.get("error") or result)
    try:
        sheet_append(home, "Distribution", HEAD, [f"{now():%Y-%m-%d %H:%M}", item["video_id"], item["episode"],
                                                  last.get("media_id") or "", last.get("permalink") or "",
                                                  "posted" if ok else "failed", "" if ok else str(last.get("error"))[:300]])
    except Exception as e:  # noqa: BLE001
        print("sheet log failed:", str(e)[:200])
    return result


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    ap.add_argument("--stock-only", action="store_true")
    ap.add_argument("--stats-only", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    home = os.path.abspath(a.home).replace("\\", "/")
    ig.load_config(home)
    cfg = read_json(f"{home}/distribution/ig_config.json", {})
    rc = 0
    if not a.stats_only:
        folder = stock(home, cfg)
        if not a.stock_only:
            try:
                print(post(home, cfg, folder, a.dry_run))
            except Exception as e:  # noqa: BLE001
                halt(home, str(e)[:300])
                rc = 1
    if not a.stock_only and not a.dry_run:
        try:
            s = stats(home)
            print("numbers", {k: s[k] for k in ("followers", "posts", "likes", "comments", "views", "reach")})
            sheet_append(home, "Instagram", STAT_HEAD, [f"{now():%Y-%m-%d %H:%M}"] + [
                "" if s[k] is None else s[k] for k in ("followers", "posts", "likes", "comments", "views", "reach")])
        except Exception as e:  # noqa: BLE001
            print("numbers failed:", str(e)[:250])
            rc = 1
    token = os.path.join(home, "secrets", "instagram_token.txt")
    if not ig.FB and time.time() - os.path.getmtime(token) > 50 * 86400:
        alert(home, "Instagram token expires soon", f"{cfg.get('name')}: the token is over 50 days old")
    return rc


if __name__ == "__main__":
    sys.exit(main())
