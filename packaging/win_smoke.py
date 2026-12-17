"""End-to-end check of an installed Windows build: run from the app dir with `uv run python`
while DouyinThaiSubtitles.exe is serving on :8000. Exits non-zero on the first failure."""

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from backend.config import AppPaths
from backend.db import Database
from backend.models import DouyinVideoMeta

API = "http://127.0.0.1:8000"
OUT = Path(sys.argv[1])  # where frames and the report go
paths = AppPaths(Path.cwd())
db = Database(paths.db_path)


def call(method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
        return json.loads(raw) if resp.headers.get_content_type() == "application/json" else raw


def wait_job(job_id: str, limit: float = 1200) -> float:
    start = time.time()
    while time.time() - start < limit:
        job = call("GET", f"/api/jobs/{job_id}")
        if job["status"] == "completed":
            return time.time() - start
        if job["status"] == "failed":
            raise SystemExit(f"job {job['stage']} failed at '{job['step']}': {job['error']}")
        time.sleep(2)
    raise SystemExit(f"job {job_id} timed out, last step: {job['step']}")


def make_sample(name: str) -> Path:
    """8 s landscape clip, no speech, four changing Chinese captions near the bottom."""
    lines = ["今天我们来做红烧肉", "先把五花肉切成块", "然后放入锅中翻炒", "最后加水炖一个小时"]
    draws = ",".join(
        f"drawtext=fontfile='C\\:/Windows/Fonts/msyh.ttc':text='{t}':fontsize=56:fontcolor=white:"
        f"borderw=3:x=(w-tw)/2:y=h*0.82:enable='between(t,{i * 2},{i * 2 + 2})'"
        for i, t in enumerate(lines))
    path = paths.raw_dir / f"{name}.mp4"
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=30:d=8",
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "8", "-vf", draws,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)
    return path


def add_video(name: str) -> int:
    vid = db.upsert_video(DouyinVideoMeta(douyin_id=name, title="红烧肉做法 #美食", like_count=1, duration_sec=8))
    db.update_video_status(vid, "new", raw_path=str(make_sample(name)))
    return vid


def check_export(vid: int, tag: str) -> dict:
    video = call("GET", f"/api/videos/{vid}")
    out = Path(video["output_path"] or "")
    assert video["status"] == "exported" and out.is_file(), f"{tag}: no export ({video['status']})"
    probe = json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
         "-of", "json", str(out)], capture_output=True, text=True, check=True).stdout)["streams"][0]
    assert probe["width"] * 16 == probe["height"] * 9, f"{tag}: not 9:16 {probe}"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "3", "-i", str(out), "-frames:v", "1",
                    str(OUT / f"{tag}.png")], check=True)
    th = [s["th_text"] for s in video["segments"]]
    assert th and all(any("฀" <= c <= "๿" for c in t) for t in th), f"{tag}: not Thai {th}"
    return {"file": out.name, "size": f"{probe['width']}x{probe['height']}", "thai": th}


OUT.mkdir(parents=True, exist_ok=True)
report: dict = {"settings": call("GET", "/api/settings")}
assert b"<html" in call("GET", "/").lower(), "UI not served"

# Manual flow: prepare (silent video -> captions read from the picture) then export
vid = add_video("smoke_manual")
report["prepare_sec"] = round(wait_job(call("POST", f"/api/videos/{vid}/prepare")["job_id"]))
report["render_sec"] = round(wait_job(call("POST", f"/api/videos/{vid}/render")["job_id"]))
report["manual"] = check_export(vid, "manual")

# Auto edit: a new video is prepared and exported with nobody pressing anything
auto = add_video("smoke_auto")
call("PUT", "/api/settings", {"auto_edit": True})
start = time.time()
while db.get_video(auto).status != "exported":
    status = db.get_video(auto).status
    if status == "error" or time.time() - start > 900:
        raise SystemExit(f"auto edit stuck at {status}")
    time.sleep(5)
report["auto_sec"] = round(time.time() - start)
report["auto"] = check_export(auto, "auto")

(OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False, indent=2))
