"""Fill C:/PhysicsChain/state.json for the Command Center row 'Physics Chain' from the YouTube Data API.
Run hourly. Uses the token saved by the one-time consent in %USERPROFILE%\\.physics_chain. Read-only: it never uploads or edits anything.
Fields (GTA6 shape read by Command Center server.py from_gta6): channel.subscribers, watch_hours_365d (None: needs the Analytics scope),
channel.avatar, up (scheduled videos), done (published videos), last.at."""
import json, os, sys, datetime as dt, re
SECRETS = os.environ.get("PHYSICS_CHAIN_SECRETS", os.path.expanduser("~/.physics_chain"))
HOME = os.environ.get("PHYSICS_CHAIN_HOME", "C:/PhysicsChain")
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube"]
CHANNEL = "UCuDS_QZKavH3OcMUTklEQ3A"

def secs(iso):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    h, mi, s = (int(x or 0) for x in m.groups()) if m else (0, 0, 0)
    return h * 3600 + mi * 60 + s

def main():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    tok = os.path.join(SECRETS, "token.json")
    creds = Credentials.from_authorized_user_file(tok, SCOPES)
    if not creds.valid:
        creds.refresh(Request()); open(tok, "w").write(creds.to_json())
    yt = build("youtube", "v3", credentials=creds)
    ch = yt.channels().list(part="id,snippet,statistics,contentDetails", mine=True).execute()["items"][0]
    if ch["id"] != CHANNEL: sys.exit("wrong channel: " + ch["id"])
    st = ch["statistics"]; up_pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, tok_p = [], None
    while True:
        r = yt.playlistItems().list(part="contentDetails", playlistId=up_pl, maxResults=50, pageToken=tok_p).execute()
        ids += [i["contentDetails"]["videoId"] for i in r["items"]]; tok_p = r.get("nextPageToken")
        if not tok_p: break
    up, done = [], []
    for i in range(0, len(ids), 50):
        for v in yt.videos().list(part="snippet,status,contentDetails", id=",".join(ids[i:i + 50])).execute()["items"]:
            kind = "Short" if secs(v["contentDetails"]["duration"]) <= 180 else "Long"
            row = dict(id=v["id"], title=v["snippet"]["title"], kind=kind, publish_at=v["status"].get("publishAt"))
            if v["status"].get("publishAt") and v["status"]["privacyStatus"] == "private": up.append(row)
            elif v["status"]["privacyStatus"] == "public": done.append(row)
    now = dt.datetime.now(dt.timezone.utc)
    state = dict(channel=dict(subscribers=int(st.get("subscriberCount", 0)), watch_hours_365d=None, views_total=int(st.get("viewCount", 0)),
                              avatar=ch["snippet"]["thumbnails"].get("default", {}).get("url"), targets=dict(subscribers=1000, watch_hours=4000)),
                 up=up, done=done, queued=0, shorts_days=None, last=dict(at=now.isoformat(timespec="seconds")))
    os.makedirs(HOME, exist_ok=True)
    tmp = os.path.join(HOME, "state.json.tmp"); open(tmp, "w", encoding="utf-8").write(json.dumps(state, indent=1))
    os.replace(tmp, os.path.join(HOME, "state.json"))
    print("ok", state["channel"]["subscribers"], "subs;", len(up), "scheduled;", len(done), "public")

if __name__ == "__main__": main()
