"""
Neon Harbor Girls - automatic Instagram poster.

Reads the token from ig_token.txt in this folder (never printed, never sent
anywhere except graph.instagram.com) and posts whatever is due in
schedule.json. Runs on a schedule in GitHub Actions (.github/workflows/post.yml), or on Windows Task Scheduler.

Commands (run in this folder):
  python post_due.py --check        test the token, show the account name
  python post_due.py --dry-run      show the next post and build its media in _render\
  python post_due.py                post everything that is due (missed posts are caught up, 4 min apart)
  python post_due.py --now FILE     post one file immediately, e.g. 2026-10-28_AM_Reina.png
"""
import datetime as dt
import json
import os
import subprocess
import sys
import time
import traceback

import requests
from PIL import Image, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
POSTS_DIR = os.path.join(HERE, "..", "01_Posts")
TOKEN_FILE = os.path.join(HERE, "ig_token.txt")
if not os.path.exists(TOKEN_FILE) and os.path.exists(TOKEN_FILE + ".txt"):
    TOKEN_FILE += ".txt"  # Windows hides extensions, so Notepad often saves ig_token.txt.txt
SCHEDULE = os.path.join(HERE, "schedule.json")
POSTED_LOG = os.path.join(HERE, "posted_log.json")
TOKEN_META = os.path.join(HERE, "token_meta.json")
LOG_TXT = os.path.join(HERE, "log.txt")
RENDER = os.path.join(HERE, "_render")
API = "https://graph.instagram.com/v23.0"
CATCH_UP_HOURS = 72   # a missed post is still posted if the laptop was off up to this long
GAP_MINUTES = 4       # wait between catch-up posts so Instagram does not see a burst
REEL_SECONDS = 8


# ---------- small helpers ----------
def log(msg):
    msg = scrub(str(msg))
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S}  {msg}"
    print(line)
    with open(LOG_TXT, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


CLOUD = bool(os.environ.get("IG_TOKEN"))   # GitHub Actions: token comes from the repository secret


def read_token():
    if CLOUD:
        return os.environ["IG_TOKEN"].strip()
    if not os.path.exists(TOKEN_FILE):
        sys.exit("ig_token.txt not found in this folder.")
    with open(TOKEN_FILE, encoding="utf-8-sig") as f:
        tok = f.read().strip()
    if not tok or any(c.isspace() for c in tok) or len(tok) < 50:
        sys.exit(f"The token file looks wrong ({len(tok)} characters, "
                 f"{'contains spaces or line breaks' if any(c.isspace() for c in tok) else 'too short'}). "
                 "It should contain only the token, on one line.")
    return tok


def api(method, path, token, **params):
    params["access_token"] = token
    r = requests.request(method, f"{API}/{path}", params=params if method == "GET" else None,
                         data=params if method != "GET" else None, timeout=60)
    try:
        body = r.json()
    except ValueError:
        body = {"raw": r.text[:300]}
    if r.status_code >= 400 or "error" in body:
        err = body.get("error", body)
        # never include the token in error text
        raise RuntimeError(f"Instagram API error on {path}: {json.dumps(err)[:500]}")
    return body


# ---------- token ----------
def maybe_refresh_token(token):
    """Long-lived tokens last 60 days; refreshing every week keeps them alive forever."""
    if CLOUD:
        return token   # the cloud copy cannot rewrite its secret; refresh the token by hand before it expires
    meta = load_json(TOKEN_META, {})
    last = meta.get("last_refresh")
    if last and (dt.datetime.now() - dt.datetime.fromisoformat(last)).days < 7:
        return token
    try:
        r = requests.get("https://graph.instagram.com/refresh_access_token",
                         params={"grant_type": "ig_refresh_token", "access_token": token}, timeout=60)
        body = r.json()
        new = body.get("access_token")
        if new:
            with open(TOKEN_FILE, "w", encoding="utf-8") as f:
                f.write(new)
            save_json(TOKEN_META, {"last_refresh": dt.datetime.now().isoformat(timespec="seconds"),
                                   "expires_in_days": round(body.get("expires_in", 0) / 86400)})
            log("Token refreshed (valid ~60 more days).")
            return new
        log("Token refresh skipped (Instagram said: %s)" % json.dumps(body.get("error", {}).get("message", ""))[:200])
    except Exception as e:  # refresh problems should never stop posting
        log(f"Token refresh failed: {e}")
    return token


def account(token):
    me = api("GET", "me", token, fields="user_id,username")
    return me.get("user_id") or me.get("id"), me.get("username")


# ---------- media ----------
def blurred_canvas(img, w, h):
    bg = img.copy()
    scale = max(w / bg.width, h / bg.height)
    bg = bg.resize((round(bg.width * scale), round(bg.height * scale)), Image.LANCZOS)
    left, top = (bg.width - w) // 2, (bg.height - h) // 2
    bg = bg.crop((left, top, left + w, top + h)).filter(ImageFilter.GaussianBlur(40))
    return Image.blend(bg, Image.new("RGB", (w, h), (10, 10, 20)), 0.35)


def fit_on(img, w, h):
    """Whole picture, nothing cropped, on a soft blurred background of itself."""
    canvas = blurred_canvas(img, w, h)
    scale = min(w / img.width, h / img.height)
    fg = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
    canvas.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
    return canvas


def make_photo(src, out):
    img = Image.open(src).convert("RGB")
    fit_on(img, 1080, 1350).save(out, "JPEG", quality=93, optimize=True)  # 4:5 feed size


def ffmpeg_exe():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def make_reel(src, out):
    img = Image.open(src).convert("RGB")
    still = out.replace(".mp4", "_still.png")
    fit_on(img, 1080, 1920).save(still)
    frames = REEL_SECONDS * 30
    vf = (f"scale=4320:7680,zoompan=z='1+0.10*on/{frames}':x='iw/2-(iw/zoom/2)':"
          f"y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30,format=yuv420p")
    cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-loop", "1", "-i", still,
           "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100",
           "-vf", vf, "-t", str(REEL_SECONDS), "-c:v", "libx264", "-preset", "veryfast",
           "-profile:v", "high", "-crf", "20", "-c:a", "aac", "-b:a", "128k",
           "-shortest", "-movflags", "+faststart", out]
    subprocess.run(cmd, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    os.remove(still)


def upload_github(path):
    """Host one media file on this public repo's 'media' branch and return its raw link.
    Each upload replaces the branch with a single fresh commit, so the repo does not grow.
    The link names the exact commit, so it can never serve an older cached file."""
    name = os.path.basename(path)
    repo = os.environ["GITHUB_REPOSITORY"]
    env = dict(os.environ, GIT_INDEX_FILE=os.path.join(RENDER, "media.index"),
               GIT_AUTHOR_NAME="neonharbor-poster", GIT_AUTHOR_EMAIL="poster@users.noreply.github.com",
               GIT_COMMITTER_NAME="neonharbor-poster", GIT_COMMITTER_EMAIL="poster@users.noreply.github.com")

    def git(*a):
        r = subprocess.run(["git", *a], cwd=HERE, env=env, capture_output=True, text=True, timeout=300)
        if r.returncode:
            raise RuntimeError(f"git {a[0]} failed: {r.stderr.strip()[-200:]}")
        return r.stdout.strip()

    os.makedirs(RENDER, exist_ok=True)
    blob = git("hash-object", "-w", os.path.abspath(path))
    git("read-tree", "--empty")
    git("update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
    commit = git("commit-tree", git("write-tree"), "-m", f"media {name}")
    for attempt in range(3):
        try:
            git("push", "-q", "--force", "origin", f"{commit}:refs/heads/media")
            break
        except Exception:
            if attempt == 2:
                raise
            time.sleep(5)

    url = f"https://raw.githubusercontent.com/{repo}/{commit}/{name}"
    with open(path, "rb") as f:
        want = f.read()
    last = ""
    for _ in range(12):     # wait until the public link serves exactly our file
        try:
            r = requests.get(url, timeout=60)
            if r.ok and r.content == want:
                log(f"Uploaded media via GitHub ({r.headers.get('content-type')}).")
                return url
            last = f"HTTP {r.status_code}, {len(r.content)} bytes"
        except Exception as e:
            last = str(e)[:100]
        time.sleep(5)
    raise RuntimeError(f"GitHub media link not reachable ({last})")


def upload_public(path):
    """Instagram fetches media from a public URL. In the cloud that is this repo; elsewhere, free file hosts."""
    if os.environ.get("GITHUB_ACTIONS"):
        return upload_github(path)
    name = os.path.basename(path)

    def litterbox(f):
        r = requests.post("https://litterbox.catbox.moe/resources/internals/api.php",
                          data={"reqtype": "fileupload", "time": "72h"}, files={"fileToUpload": (name, f)}, timeout=180)
        t = r.text.strip()
        return t if r.ok and t.startswith("https://") else f"{r.status_code} {t[:100]}"

    def uguu(f):
        r = requests.post("https://uguu.se/upload", files={"files[]": (name, f)}, timeout=180)
        try:
            u = r.json()["files"][0]["url"]
            return u if u.startswith("https://") else f"{r.status_code} {r.text[:100]}"
        except Exception:
            return f"{r.status_code} {r.text[:100]}"

    def tmpfiles(f):
        r = requests.post("https://tmpfiles.org/api/v1/upload", files={"file": (name, f)}, timeout=180)
        try:
            u = r.json()["data"]["url"].replace("http://", "https://")
            return u.replace("tmpfiles.org/", "tmpfiles.org/dl/", 1)  # direct-download link
        except Exception:
            return f"{r.status_code} {r.text[:100]}"

    def catbox(f):
        r = requests.post("https://catbox.moe/user/api.php", data={"reqtype": "fileupload"},
                          files={"fileToUpload": (name, f)}, timeout=180)
        t = r.text.strip()
        return t if r.ok and t.startswith("https://") else f"{r.status_code} {t[:100]}"

    errors = []
    for label, fn in (("uguu.se", uguu), ("litterbox", litterbox), ("tmpfiles.org", tmpfiles), ("catbox", catbox)):
        for attempt in range(2):
            try:
                with open(path, "rb") as f:
                    res = fn(f)
                if res.startswith("https://"):
                    # make sure the link really serves the file before handing it to Instagram
                    try:
                        h = requests.get(res, stream=True, timeout=60)
                        ok = h.ok and int(h.headers.get("content-length", "1")) > 0
                        h.close()
                    except Exception:
                        ok = False
                    if ok:
                        log(f"Uploaded media via {label}.")
                        return res
                    res = "link not reachable"
                errors.append(f"{label}: {res}")
            except Exception as e:
                errors.append(f"{label}: {e}")
            time.sleep(3)
    raise RuntimeError("Could not upload media to public hosting (" + " | ".join(errors[-4:]) + ")")


# ---------- publishing ----------
def wait_ready(cid, token, minutes=10):
    end = time.time() + minutes * 60
    while time.time() < end:
        st = api("GET", cid, token, fields="status_code,status").get("status_code")
        if st == "FINISHED":
            return
        if st in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram could not process the media (status {st}).")
        time.sleep(10)
    raise RuntimeError("Instagram took too long to process the media.")


def safe_publish(ig_id, token, cid, caption):
    """Publish a container. Instagram sometimes returns an error even though the post went live,
    so on any error we check before giving up, and never let the caller retry blindly."""
    try:
        return api("POST", f"{ig_id}/media_publish", token, creation_id=cid)
    except Exception as e:
        first = e
    for _ in range(4):
        time.sleep(15)
        try:
            st = api("GET", cid, token, fields="status_code")
            if st.get("status_code") == "PUBLISHED":
                recent = api("GET", f"{ig_id}/media", token, fields="id,caption", limit=5).get("data", [])
                for m in recent:
                    if (m.get("caption") or "").strip()[:60] == (caption or "").strip()[:60]:
                        log("Instagram reported an error but the post IS live - recorded as posted.")
                        return {"id": m["id"]}
                return {"id": "published-" + cid}
        except Exception:
            pass
    raise UncertainPublish(str(first))


class UncertainPublish(RuntimeError):
    pass


def publish(post, token, ig_id):
    src = os.path.join(POSTS_DIR, post["file"])
    if not os.path.exists(src):
        raise RuntimeError(f"Image missing: {src}")
    os.makedirs(RENDER, exist_ok=True)
    stem = os.path.splitext(os.path.basename(post["file"]))[0]
    kind = post["format"]

    if kind == "Carousel":
        children = []
        for f in post["files"]:
            s = os.path.join(POSTS_DIR, f)
            if not os.path.exists(s):
                raise RuntimeError(f"Image missing: {s}")
            j = os.path.join(RENDER, os.path.splitext(os.path.basename(f))[0] + ".jpg")
            make_photo(s, j)
            u = upload_public(j)
            item = api("POST", f"{ig_id}/media", token, image_url=u, is_carousel_item="true")
            wait_ready(item["id"], token, minutes=3)
            children.append(item["id"])
        c = api("POST", f"{ig_id}/media", token, media_type="CAROUSEL",
                children=",".join(children), caption=post["caption"])
        wait_ready(c["id"], token, minutes=3)
        res = safe_publish(ig_id, token, c["id"], post["caption"])
        return res["id"], f"Carousel ({len(children)} images)"

    if kind == "Reel":
        try:
            vid = os.path.join(RENDER, stem + ".mp4")
            make_reel(src, vid)
            url = upload_public(vid)
            c = api("POST", f"{ig_id}/media", token, media_type="REELS", video_url=url,
                    caption=post["caption"], share_to_feed="true")
            wait_ready(c["id"], token)
            res = safe_publish(ig_id, token, c["id"], post["caption"])
            return res["id"], "Reel"
        except Exception as e:
            log(f"Reel failed for {post['file']} ({e}) - posting it as a photo instead.")

    jpg = os.path.join(RENDER, stem + ".jpg")
    make_photo(src, jpg)
    url = upload_public(jpg)
    c = api("POST", f"{ig_id}/media", token, image_url=url, caption=post["caption"])
    wait_ready(c["id"], token, minutes=3)
    res = safe_publish(ig_id, token, c["id"], post["caption"])
    return res["id"], "Photo"


def when(post):
    return dt.datetime.fromisoformat(f"{post['date']}T{post['time']}")


def due_posts(schedule, posted, now):
    out = []
    for p in schedule:
        if p["file"] in posted:
            continue
        t = when(p)
        if t <= now and now - t <= dt.timedelta(hours=CATCH_UP_HOURS):
            out.append(p)
    return sorted(out, key=when)


def run(args):
    schedule = load_json(SCHEDULE, [])
    posted = load_json(POSTED_LOG, {})
    now = dt.datetime.now()
    manual = "--manual" in args

    if "--dry-run" in args:
        nxt = [p for p in sorted(schedule, key=when) if p["file"] not in posted and when(p) >= now - dt.timedelta(hours=CATCH_UP_HOURS)]
        if not nxt:
            print("Nothing left in the schedule.")
            return
        p = nxt[0]
        print(f"Next: #{p['n']} {p['date']} {p['time']} {p['format']} {p['file']}\n\n{p['caption']}\n")
        os.makedirs(RENDER, exist_ok=True)
        stem = os.path.splitext(os.path.basename(p["file"]))[0]
        src = os.path.join(POSTS_DIR, p["file"])
        make_photo(src, os.path.join(RENDER, stem + ".jpg"))
        if p["format"] == "Reel":
            make_reel(src, os.path.join(RENDER, stem + ".mp4"))
        print(f"Preview files are in {RENDER}  (nothing was posted)")
        return

    if manual:
        log(f"Manual run. Computer time {now:%Y-%m-%d %H:%M}. {len(schedule)} posts in schedule, {len(posted)} done. "
            f"Token file: {os.path.basename(TOKEN_FILE)} ({'found' if os.path.exists(TOKEN_FILE) else 'MISSING'})")

    token = read_token()

    if "--check" in args:
        ig_id, name = account(token)
        msg = f"Token works. Connected to Instagram account @{name} (id {ig_id})."
        log(msg)
        print(f"{len(posted)} of {len(schedule)} posts done so far.")
        return

    token = maybe_refresh_token(token)
    ig_id, name = account(token)
    if manual:
        log(f"Token works, account @{name}.")

    if "--now" in args:
        target = args[args.index("--now") + 1]
        todo = [p for p in schedule if p["file"] == target]
        if not todo:
            raise RuntimeError(f"{target} is not in schedule.json")
    else:
        todo = due_posts(schedule, posted, now)

    if not todo:
        if manual:
            nxt = [p for p in sorted(schedule, key=when) if p["file"] not in posted and when(p) > now]
            log("Nothing due right now." + (f" Next: {nxt[0]['date']} {nxt[0]['time']} {nxt[0]['file']}" if nxt else ""))
        return
    if len(todo) > 1:
        log(f"Catching up {len(todo)} missed posts, {GAP_MINUTES} min apart.")
    for k, p in enumerate(todo):
        posted = load_json(POSTED_LOG, {})          # re-read in case another run posted it meanwhile
        if p["file"] in posted and "--now" not in args:
            continue
        if k > 0:
            time.sleep(GAP_MINUTES * 60)
        log(f"Posting #{p['n']} {p['file']} ({p['format']}, due {p['date']} {p['time']})...")
        try:
            media_id, as_kind = publish(p, token, ig_id)
            posted = load_json(POSTED_LOG, {})
            posted[p["file"]] = {"media_id": media_id, "as": as_kind,
                                 "posted_at": dt.datetime.now().isoformat(timespec="seconds")}
            save_json(POSTED_LOG, posted)
            log(f"POSTED #{p['n']} {p['file']} as {as_kind} to @{name}")
        except UncertainPublish as e:
            posted = load_json(POSTED_LOG, {})
            posted[p["file"]] = {"as": "UNCERTAIN - check Instagram", "posted_at": dt.datetime.now().isoformat(timespec="seconds")}
            save_json(POSTED_LOG, posted)
            log(f"UNCERTAIN #{p['n']} {p['file']}: publish returned an error ({scrub(str(e), token)[:200]}). "
                "NOT retrying automatically to avoid duplicates - check the profile; to retry, remove it from posted_log.json.")
        except Exception as e:
            log(f"FAILED #{p['n']} {p['file']}: {scrub(str(e), token)}")
            with open(LOG_TXT, "a", encoding="utf-8") as f:
                f.write(scrub(traceback.format_exc(), token) + "\n")


def scrub(text, token=None):
    if token:
        text = text.replace(token, "***")
    try:
        with open(TOKEN_FILE, encoding="utf-8-sig") as f:
            t = f.read().strip()
        if t:
            text = text.replace(t, "***")
    except Exception:
        pass
    # Belt and braces: hide any token that appears in a URL or message
    import re as _re
    text = _re.sub(r"(access_token=)[^&\s'\")]+", r"\1***", text)
    text = _re.sub(r"IG[A-Za-z0-9_\-]{40,}", "***", text)
    return text


def main():
    try:
        with open(os.path.join(HERE, "last_run.txt"), "w", encoding="utf-8") as f:
            f.write(f"Poster last ran {dt.datetime.now():%Y-%m-%d %H:%M:%S}\n")
    except Exception:
        pass
    args = sys.argv[1:]
    special = any(a in args for a in ("--check", "--dry-run", "--now", "--manual"))
    lock = os.path.join(HERE, "posting.lock")
    try:
        if not special:
            # Quick exit when nothing is due, so hourly/startup runs stay silent and cheap.
            schedule = load_json(SCHEDULE, [])
            posted = load_json(POSTED_LOG, {})
            if not due_posts(schedule, posted, dt.datetime.now()):
                return
            if "--startup" in args:
                log("Computer started or woke up - checking for missed posts.")
        # Only one poster at a time (startup, wake-up, hourly and manual runs can overlap).
        if os.path.exists(lock) and time.time() - os.path.getmtime(lock) < 90 * 60:
            if "--manual" in args:
                log("Another posting run is already working - wait a few minutes and check log.txt.")
            return
        with open(lock, "w") as f:
            f.write(str(os.getpid()))
        # After boot/wake the network can take a minute; wait up to 10 min for it.
        import socket
        for i in range(40):
            try:
                socket.getaddrinfo("graph.instagram.com", 443)
                break
            except OSError:
                if i == 0:
                    log("Waiting for internet...")
                time.sleep(15)
        run(args)
    except SystemExit as e:
        if e.code not in (None, 0):
            log(f"STOPPED: {e.code}")
        raise
    except Exception as e:
        log(f"ERROR: {scrub(str(e))}")
        with open(LOG_TXT, "a", encoding="utf-8") as f:
            f.write(scrub(traceback.format_exc()) + "\n")
        print(scrub(traceback.format_exc()))
    finally:
        try:
            if os.path.exists(lock) and open(lock).read().strip() == str(os.getpid()):
                os.remove(lock)
        except Exception:
            pass


if __name__ == "__main__":
    main()
