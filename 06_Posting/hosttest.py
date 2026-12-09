import requests, os, json
from PIL import Image
Image.new("RGB",(1080,1350),(200,30,60)).save("ht.jpg","JPEG")
out={}
def chk(u):
    try:
        h=requests.get(u,timeout=60,allow_redirects=True); return {"code":h.status_code,"ctype":h.headers.get("content-type"),"len":len(h.content),"jpeg":h.content[:3]==b"\xff\xd8\xff","final":h.url[:80]}
    except Exception as e: return {"err":str(e)[:120]}
def tryit(label,fn):
    try:
        with open("ht.jpg","rb") as f: u=fn(f)
        out[label]={"url":u[:100]}
        if u.startswith("http"): out[label].update(chk(u))
    except Exception as e: out[label]={"err":str(e)[:150]}
tryit("uguu",lambda f: (lambda r: r.json()["files"][0]["url"] if r.ok else f"{r.status_code} {r.text[:80]}")(requests.post("https://uguu.se/upload",files={"files[]":("ht.jpg",f)},timeout=120)))
tryit("litterbox",lambda f: requests.post("https://litterbox.catbox.moe/resources/internals/api.php",data={"reqtype":"fileupload","time":"1h"},files={"fileToUpload":("ht.jpg",f)},timeout=120).text.strip()[:120])
tryit("catbox",lambda f: requests.post("https://catbox.moe/user/api.php",data={"reqtype":"fileupload"},files={"fileToUpload":("ht.jpg",f)},timeout=120).text.strip()[:120])
tryit("tmpfiles",lambda f: requests.post("https://tmpfiles.org/api/v1/upload",files={"file":("ht.jpg",f)},timeout=120).json()["data"]["url"].replace("http://","https://").replace("tmpfiles.org/","tmpfiles.org/dl/",1))
tryit("0x0",lambda f: requests.post("https://0x0.st",files={"file":("ht.jpg",f)},headers={"User-Agent":"neonharbor-poster/1.0"},timeout=120).text.strip()[:120])
tryit("filebin",lambda f: (lambda r: f"https://filebin.net/neonharbortest{os.getpid()}/ht.jpg" if r.ok else f"{r.status_code}")(requests.post(f"https://filebin.net/neonharbortest{os.getpid()}/ht.jpg",data=f.read(),headers={"Content-Type":"image/jpeg"},timeout=120)))
json.dump(out,open("hosttest.json","w"),indent=1); print(json.dumps(out,indent=1))
