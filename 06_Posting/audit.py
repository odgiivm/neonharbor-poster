"""Read-only Instagram audit: profile, every post's stats, account insights, audience.
Writes audit.json (no token inside). Never posts anything."""
import json, os, sys, time, datetime as dt
import requests
G = "https://graph.instagram.com/v21.0"
TOKEN = os.environ["IG_TOKEN"].strip()
OUT = {"generated": dt.datetime.now().isoformat(timespec="seconds"), "errors": []}

def get(path, **p):
    p["access_token"] = TOKEN
    r = requests.get(f"{G}/{path}", params=p, timeout=60)
    j = r.json()
    if "error" in j:
        raise RuntimeError(j["error"].get("message", "error"))
    return j

def safe(label, fn):
    try:
        return fn()
    except Exception as e:
        OUT["errors"].append(f"{label}: {str(e)[:200]}")
        return None

me = get("me", fields="user_id,username,name,biography,website,followers_count,follows_count,media_count,account_type,profile_picture_url")
ig = me.get("user_id") or me.get("id")
OUT["profile"] = me

media, url, params = [], f"{ig}/media", {"fields": "id,caption,media_type,media_product_type,timestamp,like_count,comments_count,permalink", "limit": 50}
while url and len(media) < 300:
    j = safe("media list", lambda: get(url, **params))
    if not j: break
    media += j.get("data", [])
    nxt = j.get("paging", {}).get("cursors", {}).get("after")
    if not nxt or not j.get("paging", {}).get("next"): break
    params["after"] = nxt
for m in media:
    metrics = "reach,saved,shares,total_interactions,views" 
    ins = safe(f"insights {m['id']}", lambda: get(f"{m['id']}/insights", metric=metrics))
    if ins:
        m["insights"] = {d["name"]: (d.get("values") or [{}])[0].get("value", d.get("total_value", {}).get("value")) for d in ins.get("data", [])}
    time.sleep(0.3)
OUT["media"] = media

since = int((dt.datetime.now() - dt.timedelta(days=28)).timestamp()); until = int(time.time())
OUT["account_daily"] = safe("account reach/followers", lambda: get(f"{ig}/insights", metric="reach,follower_count", period="day", since=since, until=until))
OUT["account_totals"] = safe("account totals", lambda: get(f"{ig}/insights", metric="reach,views,profile_views,accounts_engaged,total_interactions,likes,comments,saves,shares,follows_and_unfollows,website_clicks",
                                                         metric_type="total_value", period="day", since=since, until=until))
OUT["audience"] = {}
for b in ("country", "age", "gender", "city"):
    OUT["audience"][b] = safe(f"audience {b}", lambda: get(f"{ig}/insights", metric="follower_demographics", period="lifetime", timeframe="this_month", breakdown=b, metric_type="total_value"))
OUT["engaged_audience_country"] = safe("engaged country", lambda: get(f"{ig}/insights", metric="engaged_audience_demographics", period="lifetime", timeframe="this_month", breakdown="country", metric_type="total_value"))
OUT["online_followers"] = safe("online followers", lambda: get(f"{ig}/insights", metric="online_followers", period="lifetime", since=since, until=until))
json.dump(OUT, open("audit.json", "w"), ensure_ascii=False, indent=1)
print(f"audit done: {len(media)} posts, {len(OUT['errors'])} errors")
