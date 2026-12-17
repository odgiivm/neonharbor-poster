"""Checks that Instagram accepts media hosted on GitHub. Creates containers only - NOTHING is published.
(Unpublished containers expire by themselves after 24 hours.)"""
import json
import os

import post_due as P

FILE = "2026-12-17_PM_Hana.png"
out = {"file": FILE}
try:
    token = P.read_token()
    ig_id, name = P.account(token)
    os.makedirs(P.RENDER, exist_ok=True)
    src = os.path.join(P.POSTS_DIR, FILE)
    jpg, mp4 = os.path.join(P.RENDER, "test.jpg"), os.path.join(P.RENDER, "test.mp4")
    P.make_photo(src, jpg)
    P.make_reel(src, mp4)
    for kind, path, extra in (("photo", jpg, {}), ("reel", mp4, {"media_type": "REELS"})):
        try:
            url = P.upload_public(path)
            key = "video_url" if kind == "reel" else "image_url"
            c = P.api("POST", f"{ig_id}/media", token, caption="host test", **{key: url}, **extra)
            P.wait_ready(c["id"], token)
            out[kind] = "ACCEPTED by Instagram (not published)"
        except Exception as e:
            out[kind] = "FAILED: " + P.scrub(str(e), token)[:300]
except (Exception, SystemExit) as e:
    out["error"] = P.scrub(str(e))[:300]
with open("hosttest.json", "w", encoding="utf-8") as f:
    json.dump(out, f, indent=1)
print(json.dumps(out, indent=1))
