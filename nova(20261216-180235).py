import os
import sys
import re
import time
import subprocess
import tempfile
import importlib.util
from pathlib import Path
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import streamlit as st

# One-file deployment: install Python dependencies automatically on first startup.
def ensure_package(import_name, package_name=None):
    if importlib.util.find_spec(import_name) is None:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", package_name or import_name])

for mod, pkg in [
    ("yt_dlp", "yt-dlp"),
    ("requests", "requests"),
    ("imageio_ffmpeg", "imageio-ffmpeg"),
]:
    ensure_package(mod, pkg)

import yt_dlp
import requests
import imageio_ffmpeg

st.set_page_config(page_title="NOVA AI Clip Bot", page_icon="🎬", layout="wide")
st.title("🎬 NOVA AI CLIP BOT")
st.caption("Single-file cloud app • Use only videos you own or have permission to edit and publish.")

ROOT = Path(tempfile.gettempdir()) / "nova_ai_clip_bot"
DOWNLOADS = ROOT / "downloads"
CLIPS = ROOT / "clips"
DOWNLOADS.mkdir(parents=True, exist_ok=True)
CLIPS.mkdir(parents=True, exist_ok=True)
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

def run_ffmpeg(args):
    p = subprocess.run([FFMPEG] + args, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout or "FFmpeg failed")[-2200:])
    return p

def get_duration(path):
    # Read duration from FFmpeg metadata output; avoids a separate ffprobe system package.
    p = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True)
    text = p.stderr or p.stdout
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", text)
    if not m:
        raise RuntimeError("Video duration read nahi ho saki. MP4/MOV file try karo.")
    return int(m.group(1))*3600 + int(m.group(2))*60 + float(m.group(3))

def download_video(url):
    opts = {
        "outtmpl": str(DOWNLOADS / "%(title).60s-%(id)s.%(ext)s"),
        "format": "best[height<=1080][ext=mp4]/best[height<=1080]/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "merge_output_format": "mp4",
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        path = Path(ydl.prepare_filename(info))
        if not path.exists():
            found = sorted(DOWNLOADS.glob(f"*{info.get('id','')}*"), key=lambda x: x.stat().st_mtime, reverse=True)
            if not found:
                raise FileNotFoundError("Downloaded video file nahi mili.")
            path = found[0]
        return path, info

def transcribe(path, api_key):
    if not api_key:
        return []
    with open(path, "rb") as f:
        r = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {api_key}"},
            files={"file": (path.name, f, "video/mp4")},
            data={"model": "whisper-large-v3-turbo", "response_format": "verbose_json"},
            timeout=600,
        )
    r.raise_for_status()
    return r.json().get("segments", [])

def choose_moments(segments, duration, clip_len, max_clips):
    ranked = []
    hooks = ["why", "how", "secret", "never", "best", "worst", "crazy", "imagine",
             "mistake", "truth", "shocking", "important", "money", "life", "actually"]
    for seg in segments:
        text = str(seg.get("text", "")).strip()
        if not text:
            continue
        start = float(seg.get("start", 0))
        score = 1 + min(len(text)/100, 2) + sum(0.4 for w in hooks if w in text.lower())
        ranked.append((score, max(0, min(start-clip_len*0.2, duration-clip_len))))
    if not ranked:
        # Fallback is evenly spaced, NOT AI viral-moment detection.
        count = min(max_clips, max(1, int(duration // clip_len)))
        return [i * max(0, duration-clip_len) / max(1, count-1) for i in range(count)]
    chosen = []
    for score, start in sorted(ranked, reverse=True):
        if all(abs(start-x) >= clip_len*0.8 for x in chosen):
            chosen.append(start)
        if len(chosen) >= max_clips:
            break
    return sorted(chosen)

def create_clip(source, start, length, dest):
    vf = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    run_ffmpeg(["-y", "-ss", str(start), "-i", str(source), "-t", str(length),
                "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(dest)])

def global_schedule(days=7):
    now = datetime.now(ZoneInfo("Asia/Karachi"))
    targets = [
        ("UK", "Europe/London", [(18, 0), (20, 0)]),
        ("USA", "America/New_York", [(18, 0), (20, 0)]),
        ("Worldwide", "UTC", [(12, 0), (15, 0)]),
    ]
    rows = []
    for d in range(days):
        date = (now + timedelta(days=d)).date()
        for region, tzname, slots in targets:
            tz = ZoneInfo(tzname)
            for h, m in slots:
                local = datetime(date.year, date.month, date.day, h, m, tzinfo=tz)
                pk = local.astimezone(ZoneInfo("Asia/Karachi"))
                if pk > now:
                    rows.append({"Pakistan time": pk.strftime("%a %d %b, %I:%M %p"),
                                 "Audience": region,
                                 "Local time": local.strftime("%I:%M %p %Z")})
    return rows

with st.sidebar:
    st.header("⚙️ Clip settings")
    clip_len = st.slider("Clip duration (seconds)", 20, 60, 45)
    max_clips = st.slider("Maximum clips per video", 1, 50, 20)
    groq_key = st.text_input("Groq API key (optional; AI transcript analysis)", type="password")
    st.caption("Groq key ke baghair app evenly spaced clips banayegi, viral moments AI se identify nahi honge.")

st.subheader("🌍 UK • USA • Worldwide")
st.caption("English videos ke liye suggested starting schedule. Yeh viral views ki guarantee nahi; apne account analytics se timings improve karo.")
rows = global_schedule()
st.dataframe(rows, use_container_width=True, hide_index=True)
st.download_button("Download 7-day schedule CSV",
                   data="Pakistan time,Audience,Local time\n" + "\n".join(
                       f"{r['Pakistan time']},{r['Audience']},{r['Local time']}" for r in rows),
                   file_name="nova_schedule.csv", mime="text/csv")

st.divider()
url = st.text_input("Video link paste karo (supported public URL)")
uploaded = st.file_uploader("Ya mobile se video upload karo", type=["mp4", "mov", "mkv", "webm"])
rights = st.checkbox("I own this video or have permission to edit and publish it.")
if st.button("🚀 Create clips", type="primary", disabled=not rights):
    if not url.strip() and uploaded is None:
        st.error("Video link paste karo ya file upload karo.")
    else:
        try:
            with st.spinner("Video load ho rahi hai..."):
                if uploaded:
                    source = DOWNLOADS / re.sub(r"[^A-Za-z0-9._-]", "_", uploaded.name)
                    source.write_bytes(uploaded.getbuffer())
                    info = {"title": Path(uploaded.name).stem, "id": str(int(time.time()))}
                else:
                    source, info = download_video(url.strip())
            duration = get_duration(source)
            st.success(f"Video ready: {info.get('title','Video')} • {duration/60:.1f} minutes")
            with st.spinner("Moments analyze ho rahe hain aur clips ban rahi hain..."):
                segments = transcribe(source, groq_key.strip())
                starts = choose_moments(segments, duration, clip_len, max_clips)
                made = []
                bar = st.progress(0)
                for i, start in enumerate(starts, 1):
                    length = min(clip_len, duration-start)
                    if length < 10:
                        continue
                    dest = CLIPS / f"{info.get('id','video')}_clip_{i:02d}.mp4"
                    create_clip(source, start, length, dest)
                    made.append(dest)
                    bar.progress(i/max(1, len(starts)))
            st.session_state["clips"] = [str(x) for x in made]
            st.success(f"{len(made)} clips ready.")
            if not segments:
                st.warning("Groq key nahi di gayi, is liye clips evenly spaced hain; yeh AI viral selection nahi hai.")
        except Exception as e:
            st.error(f"Error: {e}")
            st.info("Har website ka link download nahi hota. Kuch sites login, DRM ya access restrictions lagati hain. Apni permitted video file upload karna zyada reliable hai.")

if st.session_state.get("clips"):
    st.subheader("✂️ Your clips")
    for i, filename in enumerate(st.session_state["clips"], 1):
        f = Path(filename)
        if f.exists():
            with st.expander(f"Clip {i}", expanded=(i == 1)):
                st.video(str(f))
                st.download_button("Download clip", f.read_bytes(), file_name=f.name,
                                   mime="video/mp4", key=f"download_{i}")

st.divider()
st.subheader("📤 Social publishing")
st.warning("Is one-file edition mein social media auto-upload abhi enabled nahi hai. YouTube, Instagram aur TikTok par direct publishing ke liye har platform ki official API approval/OAuth aur account permissions configure karni hoti hain. Yeh app un restrictions ko bypass nahi karti.")
st.caption("Passwords/2FA codes app mein paste na karein. Official OAuth/API integrations hi use karein.")
