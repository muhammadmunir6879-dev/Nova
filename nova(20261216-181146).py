# NOVA AI CLIP BOT — single-file Streamlit app
# Deploy on Streamlit Community Cloud with this file as the app entry point.
# Use only videos you own or have permission to edit and publish.

import os
import re
import sys
import time
import subprocess
import tempfile
import importlib.util
from pathlib import Path
from datetime import datetime, timedelta, timezone

import streamlit as st

st.set_page_config(page_title="NOVA AI Clip Bot", page_icon="🎬", layout="wide")

# Install app-specific packages if they are not present in the cloud environment.
# Streamlit itself is provided by Streamlit Community Cloud.
def install_if_missing(import_name, package_name):
    try:
        if importlib.util.find_spec(import_name) is None:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", package_name],
                capture_output=True, text=True, timeout=300
            )
            if result.returncode != 0:
                raise RuntimeError((result.stderr or result.stdout or "pip install failed")[-1800:])
    except Exception as exc:
        raise RuntimeError(f"Dependency install failed for {package_name}: {exc}") from exc

@st.cache_resource(show_spinner="Installing video tools for first use...")
def load_video_tools():
    install_if_missing("yt_dlp", "yt-dlp")
    install_if_missing("imageio_ffmpeg", "imageio-ffmpeg")
    import yt_dlp
    import imageio_ffmpeg
    return yt_dlp, imageio_ffmpeg.get_ffmpeg_exe()

try:
    yt_dlp, FFMPEG = load_video_tools()
except Exception as exc:
    st.error("NOVA could not install its video tools in this hosting environment.")
    st.code(str(exc))
    st.info("Check Streamlit Cloud → Manage app → Logs. If package installation is blocked, the cloud host must allow pip downloads.")
    st.stop()

ROOT = Path(tempfile.gettempdir()) / "nova_ai_clip_bot"
DOWNLOADS = ROOT / "downloads"
CLIPS = ROOT / "clips"
DOWNLOADS.mkdir(parents=True, exist_ok=True)
CLIPS.mkdir(parents=True, exist_ok=True)

def ffmpeg(args):
    result = subprocess.run([FFMPEG] + args, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "FFmpeg processing failed")[-2000:])
    return result

def video_duration(path):
    result = subprocess.run([FFMPEG, "-i", str(path)], capture_output=True, text=True)
    output = result.stderr or result.stdout
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output)
    if not match:
        raise RuntimeError("Video duration read nahi ho saki. MP4 ya MOV file upload karke try karein.")
    return int(match.group(1))*3600 + int(match.group(2))*60 + float(match.group(3))

def fetch_video(url):
    options = {
        "outtmpl": str(DOWNLOADS / "%(id)s_%(title).50s.%(ext)s"),
        "format": "best[height<=1080][ext=mp4]/best[height<=1080]/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "merge_output_format": "mp4",
        "retries": 2,
        "socket_timeout": 30,
    }
    with yt_dlp.YoutubeDL(options) as downloader:
        info = downloader.extract_info(url, download=True)
        expected = Path(downloader.prepare_filename(info))
    if expected.exists():
        return expected, info
    possible = sorted(DOWNLOADS.glob(f"{info.get('id', '')}_*"), key=lambda x: x.stat().st_mtime, reverse=True)
    if not possible:
        raise RuntimeError("Download complete hui lekin output file nahi mili. Is website ka link unsupported ya restricted ho sakta hai.")
    return possible[0], info

def groq_transcript(path, api_key):
    if not api_key:
        return []
    # Import requests only when the optional transcription feature is used.
    install_if_missing("requests", "requests")
    import requests
    with open(path, "rb") as media:
        response = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {api_key}"},
            files={"file": (path.name, media, "video/mp4")},
            data={"model": "whisper-large-v3-turbo", "response_format": "verbose_json"},
            timeout=600,
        )
    response.raise_for_status()
    return response.json().get("segments", [])

def pick_clips(segments, duration, clip_seconds, limit):
    ranked = []
    keywords = ("why", "how", "secret", "never", "best", "worst", "crazy",
                "imagine", "mistake", "truth", "shocking", "important",
                "money", "life", "actually", "believe")
    for segment in segments:
        words = str(segment.get("text", "")).strip()
        if not words:
            continue
        start = float(segment.get("start", 0))
        score = 1 + min(len(words) / 100, 2)
        score += sum(0.35 for word in keywords if word in words.lower())
        start = max(0, min(start - clip_seconds * 0.2, max(0, duration - clip_seconds)))
        ranked.append((score, start))
    if not ranked:
        # Fallback: evenly spaced segments, not AI viral-moment selection.
        count = min(limit, max(1, int(duration // clip_seconds)))
        if count == 1:
            return [0.0]
        return [i * max(0, duration - clip_seconds) / (count - 1) for i in range(count)]
    selected = []
    for score, start in sorted(ranked, reverse=True):
        if all(abs(start - old) >= clip_seconds * 0.8 for old in selected):
            selected.append(start)
        if len(selected) >= limit:
            break
    return sorted(selected)

def render_clip(source, start, seconds, destination):
    video_filter = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    ffmpeg([
        "-y", "-ss", str(start), "-i", str(source), "-t", str(seconds),
        "-vf", video_filter, "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "23", "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", str(destination)
    ])

def schedule_rows():
    # Simple Pakistan-time display; audience local times are suggested planning windows.
    try:
        from zoneinfo import ZoneInfo
        pk_tz = ZoneInfo("Asia/Karachi")
        regions = [
            ("UK", ZoneInfo("Europe/London"), [(18, 0), (20, 0)]),
            ("USA (Eastern)", ZoneInfo("America/New_York"), [(18, 0), (20, 0)]),
            ("Worldwide (UTC)", timezone.utc, [(12, 0), (15, 0)]),
        ]
        now = datetime.now(pk_tz)
        rows = []
        for day in range(7):
            day_date = (now + timedelta(days=day)).date()
            for region, tz, slots in regions:
                for hour, minute in slots:
                    local = datetime(day_date.year, day_date.month, day_date.day, hour, minute, tzinfo=tz)
                    pk = local.astimezone(pk_tz)
                    if pk > now:
                        rows.append({
                            "Pakistan time": pk.strftime("%a %d %b %I:%M %p"),
                            "Target audience": region,
                            "Audience local time": local.strftime("%I:%M %p %Z"),
                        })
        rows.sort(key=lambda item: item["Pakistan time"])
        return rows
    except Exception:
        return [
            {"Pakistan time": "Suggested: 10:00 PM PKT", "Target audience": "UK", "Audience local time": "Evening"},
            {"Pakistan time": "Suggested: 5:00 AM PKT", "Target audience": "USA", "Audience local time": "Evening"},
            {"Pakistan time": "Suggested: 5:00 PM PKT", "Target audience": "Worldwide", "Audience local time": "Midday UTC"},
        ]

st.title("🎬 NOVA AI CLIP BOT")
st.caption("Mobile-friendly cloud video clipping dashboard")

with st.sidebar:
    st.header("Clip settings")
    clip_seconds = st.slider("Clip duration", 20, 60, 45)
    clip_limit = st.slider("Maximum clips per source video", 1, 50, 20)
    groq_key = st.text_input("Groq API key (optional)", type="password")
    st.caption("Groq key se transcript-based moment scoring hoti hai. Baghair key clips evenly spaced hongi.")

st.subheader("🌍 UK • USA • Worldwide")
st.caption("Yeh suggested starting windows hain, viral views ki guarantee nahi. Account analytics ke mutabiq timings badalni chahiye.")
rows = schedule_rows()
st.dataframe(rows, use_container_width=True, hide_index=True)

st.divider()
st.subheader("1. Video source")
video_url = st.text_input("Supported public video URL paste karein")
video_file = st.file_uploader("Ya apni video file upload karein", type=["mp4", "mov", "mkv", "webm"])
permission = st.checkbox("I own this video or have permission to edit and publish it.")

if st.button("🚀 Create clips", type="primary", disabled=not permission):
    if not video_url.strip() and video_file is None:
        st.error("Pehle video link paste karein ya file upload karein.")
    else:
        try:
            with st.spinner("Video load ho rahi hai..."):
                if video_file is not None:
                    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", video_file.name)
                    source = DOWNLOADS / f"{int(time.time())}_{safe_name}"
                    source.write_bytes(video_file.getbuffer())
                    info = {"id": str(int(time.time())), "title": Path(safe_name).stem}
                else:
                    source, info = fetch_video(video_url.strip())
            duration = video_duration(source)
            if duration < 10:
                raise RuntimeError("Video bohat chhoti hai.")
            st.success(f"Video ready: {info.get('title', 'Video')} ({duration/60:.1f} minutes)")
            with st.spinner("Clips create ho rahi hain..."):
                transcript = groq_transcript(source, groq_key.strip())
                starts = pick_clips(transcript, duration, clip_seconds, clip_limit)
                created = []
                progress = st.progress(0)
                for index, start in enumerate(starts, 1):
                    length = min(clip_seconds, duration - start)
                    if length < 10:
                        continue
                    destination = CLIPS / f"{info.get('id', 'video')}_clip_{index:02d}.mp4"
                    render_clip(source, start, length, destination)
                    created.append(str(destination))
                    progress.progress(index / max(1, len(starts)))
            st.session_state["nova_created_clips"] = created
            if not transcript:
                st.warning("Transcript AI use nahi hui. Clips evenly spaced hain; viral moments ki AI selection nahi hui.")
            st.success(f"{len(created)} clips ready hain.")
        except Exception as error:
            st.error("Video process nahi ho saki.")
            st.code(str(error))
            st.info("Agar URL kaam na kare to apni authorized MP4 file upload karein. Kuch websites login, DRM ya download restrictions lagati hain.")

st.subheader("2. Created clips")
for index, filename in enumerate(st.session_state.get("nova_created_clips", []), 1):
    clip_path = Path(filename)
    if clip_path.exists():
        with st.expander(f"Clip {index}", expanded=(index == 1)):
            st.video(str(clip_path))
            st.download_button(
                "Download MP4",
                data=clip_path.read_bytes(),
                file_name=clip_path.name,
                mime="video/mp4",
                key=f"nova_download_{index}",
            )

st.divider()
st.subheader("3. Social media publishing")
st.warning(
    "TikTok, Instagram aur YouTube par automatic upload is file mein abhi active nahi. "
    "Har platform ke official API/OAuth permissions, app approval aur publishing setup ki zaroorat hoti hai."
)
st.caption("Apne passwords ya 2FA codes share na karein. Official account authorization hi use karein.")
