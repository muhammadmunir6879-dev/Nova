import os
import re
import json
import time
import tempfile
import subprocess
from pathlib import Path
from datetime import datetime

import streamlit as st
import requests
import yt_dlp

APP_DIR = Path("nova_data")
DOWNLOADS = APP_DIR / "downloads"
CLIPS = APP_DIR / "clips"
for p in (APP_DIR, DOWNLOADS, CLIPS):
    p.mkdir(parents=True, exist_ok=True)


from datetime import timedelta
from zoneinfo import ZoneInfo
import csv
import io

def build_global_schedule(days=7):
    """Suggested UK, USA and worldwide windows, shown in Pakistan time."""
    now = datetime.now(ZoneInfo("Asia/Karachi"))
    targets = [
        ("UK", "Europe/London", [(18, 0), (20, 0)]),
        ("USA", "America/New_York", [(18, 0), (20, 0)]),
        ("Worldwide", "UTC", [(12, 0), (15, 0)]),
    ]
    rows = []
    for day_offset in range(days):
        date_pk = (now + timedelta(days=day_offset)).date()
        for region, tz_name, windows in targets:
            tz = ZoneInfo(tz_name)
            for hour, minute in windows:
                local_dt = datetime(date_pk.year, date_pk.month, date_pk.day, hour, minute, tzinfo=tz)
                pk_dt = local_dt.astimezone(ZoneInfo("Asia/Karachi"))
                if pk_dt > now:
                    rows.append({
                        "Pakistan time": pk_dt.strftime("%a %d %b %Y, %I:%M %p"),
                        "Target": region,
                        "Target local time": local_dt.strftime("%a %d %b, %I:%M %p %Z"),
                        "Platform": "TikTok / Instagram / YouTube",
                    })
    rows.sort(key=lambda r: datetime.strptime(r["Pakistan time"], "%a %d %b %Y, %I:%M %p"))
    return rows

def schedule_csv(rows):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=["Pakistan time", "Target", "Target local time", "Platform"])
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()

st.set_page_config(page_title="NOVA AI Clip Bot", page_icon="🎬", layout="wide")
st.title("🎬 NOVA AI CLIP BOT")
st.caption("Cloud video clipping dashboard • Use only videos you own or have permission to edit and publish.")

def run_cmd(cmd):
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or result.stdout or "Command failed")[-2500:])
    return result.stdout

def download_video(url):
    opts = {
        "outtmpl": str(DOWNLOADS / "%(title).80s-%(id)s.%(ext)s"),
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
            candidates = sorted(DOWNLOADS.glob(f"*{info.get('id','')}*"), key=lambda x: x.stat().st_mtime, reverse=True)
            if not candidates:
                raise FileNotFoundError("Downloaded video file was not found.")
            path = candidates[0]
        if path.suffix.lower() != ".mp4":
            mp4 = path.with_suffix(".mp4")
            run_cmd(["ffmpeg", "-y", "-i", str(path), "-c", "copy", str(mp4)])
            path = mp4
    return path, info

def get_duration(path):
    out = run_cmd(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                   "-of", "default=noprint_wrappers=1:nokey=1", str(path)])
    return float(out.strip())

def transcribe(path, groq_key):
    """Optional Groq Whisper transcription. Requires internet and a valid Groq API key."""
    if not groq_key:
        return []
    with open(path, "rb") as f:
        response = requests.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {groq_key}"},
            files={"file": (path.name, f, "video/mp4")},
            data={"model": "whisper-large-v3-turbo", "response_format": "verbose_json"},
            timeout=600,
        )
    response.raise_for_status()
    data = response.json()
    return data.get("segments", [])

def rank_segments(segments, duration, clip_len, max_clips):
    """Rank transcript windows using speech/activity cues; fallback to evenly spaced clips."""
    candidates = []
    if segments:
        for seg in segments:
            start = max(0.0, float(seg.get("start", 0)))
            text = str(seg.get("text", "")).strip()
            if not text:
                continue
            low = text.lower()
            score = 1.0 + min(len(text) / 120, 1.5)
            keywords = ["why", "how", "secret", "never", "best", "worst", "crazy", " unbelievable",
                        "imagine", "mistake", "truth", "shocking", "important", "but", "because",
                        "money", "love", "life", "actually", "first", "only"]
            score += sum(0.35 for w in keywords if w.strip() in low)
            center = max(0, min(start - clip_len * 0.25, duration - clip_len))
            candidates.append((score, center))
    if not candidates:
        step = max(clip_len, duration / max(1, max_clips))
        t = 0.0
        while t + min(clip_len, duration) <= duration and len(candidates) < max_clips * 3:
            candidates.append((1.0, t))
            t += step
    # Prefer high scores but avoid clips that overlap heavily.
    chosen = []
    for score, start in sorted(candidates, reverse=True):
        if all(abs(start - old) >= clip_len * 0.8 for old in chosen):
            chosen.append(start)
        if len(chosen) >= max_clips:
            break
    return sorted(chosen)

def make_clip(source, start, length, output, burn_subtitles=False):
    # 9:16 crop, scale to 1080x1920. Crop center; source remains unchanged.
    vf = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920"
    cmd = ["ffmpeg", "-y", "-ss", str(start), "-i", str(source), "-t", str(length),
           "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
           "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(output)]
    run_cmd(cmd)

def youtube_upload(video_path, title, description, client_secret_file, token_file):
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    scopes = ["https://www.googleapis.com/auth/youtube.upload"]
    creds = None
    if os.path.exists(token_file):
        creds = Credentials.from_authorized_user_file(token_file, scopes)
    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
    if not creds or not creds.valid:
        flow = InstalledAppFlow.from_client_secrets_file(client_secret_file, scopes)
        creds = flow.run_console()
        with open(token_file, "w", encoding="utf-8") as f:
            f.write(creds.to_json())
    youtube = build("youtube", "v3", credentials=creds)
    body = {"snippet": {"title": title[:100], "description": description[:5000], "categoryId": "22"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False}}
    request = youtube.videos().insert(part="snippet,status", body=body,
        media_body=MediaFileUpload(str(video_path), chunksize=-1, resumable=True))
    response = request.execute()
    return response.get("id")

def instagram_upload(video_path, caption, ig_user_id, access_token):
    # Instagram Graph API Reel publishing; account must be eligible and video URL must be publicly reachable.
    # Local cloud files are not directly fetchable by Meta. This adapter intentionally requires a public video URL.
    raise RuntimeError("Instagram Reels API needs a publicly reachable video URL (for example, approved cloud storage) and a Meta access token. This app does not expose your local file publicly.")

def tiktok_upload(video_path, title, access_token):
    # TikTok Content Posting API direct post requires app approval, user authorization and creator eligibility.
    raise RuntimeError("TikTok auto-posting needs an approved Content Posting API app, OAuth authorization and creator eligibility. Add the approved integration before enabling direct posting.")

def safe_title(info, index):
    title = re.sub(r"\s+", " ", str(info.get("title", "Video"))).strip()
    return f"{title[:65]} | Clip {index}"

with st.sidebar:
    st.header("⚙️ Settings")
    clip_len = st.slider("Clip duration (seconds)", 20, 60, 45)
    max_clips = st.slider("Maximum clips per video", 1, 50, 20)
    groq_key = st.text_input("Groq API key (optional, for transcript-based moment detection)", type="password")
    st.caption("Without a Groq key, clips are cut at evenly spaced intervals. That is not true AI viral-moment detection.")
    st.divider()
    st.subheader("YouTube upload")
    yt_client = st.text_input("OAuth client file path", value="client_secret.json")
    yt_token = st.text_input("YouTube token file", value="youtube_token.json")
    yt_public = st.checkbox("Publish YouTube Shorts publicly", value=False)
    st.caption("You must upload an OAuth client_secret.json file to the app's cloud workspace. First authorization may require a browser/console flow.")


st.subheader("🌍 UK, USA & Worldwide audience")
st.write("English-first publishing plan. Suggested posting windows are converted into Pakistan time.")
st.caption("These are starting suggestions, not guaranteed viral times. The best schedule must be refined using your own account analytics and watch-time data.")
schedule_rows = build_global_schedule(7)
if schedule_rows:
    st.dataframe(schedule_rows, use_container_width=True, hide_index=True)
    st.download_button(
        "⬇️ Download 7-day posting schedule (CSV)",
        data=schedule_csv(schedule_rows),
        file_name="nova_global_posting_schedule.csv",
        mime="text/csv",
    )
st.info("Target regions: UK evening, USA Eastern evening and worldwide midday UTC. Time-zone changes are handled automatically.")

url = st.text_input("Paste a supported video URL")
uploaded = st.file_uploader("Or upload a video file", type=["mp4", "mov", "mkv", "webm"])
rights = st.checkbox("I own this video or have permission to edit and publish it.")
make_btn = st.button("🚀 Create clips", type="primary", disabled=not rights)

if make_btn:
    if not url.strip() and uploaded is None:
        st.error("Paste a video link or upload a file.")
    else:
        try:
            with st.spinner("Getting video..."):
                if uploaded is not None:
                    source = DOWNLOADS / uploaded.name
                    source.write_bytes(uploaded.getbuffer())
                    info = {"title": Path(uploaded.name).stem, "id": str(int(time.time()))}
                else:
                    source, info = download_video(url.strip())
            duration = get_duration(source)
            if duration < 10:
                st.error("Video is too short.")
                st.stop()
            st.success(f"Video ready: {info.get('title','Video')} • {duration/60:.1f} minutes")
            with st.spinner("Analyzing speech and selecting clip moments..."):
                segments = transcribe(source, groq_key.strip())
                starts = rank_segments(segments, duration, clip_len, max_clips)
            if not segments:
                st.warning("Transcript AI was not used. Add a Groq API key for transcript-based selection; current clips use evenly spaced sections.")
            made = []
            progress = st.progress(0)
            for i, start in enumerate(starts, 1):
                length = min(clip_len, duration - start)
                if length < 10:
                    continue
                out = CLIPS / f"{info.get('id','video')}_clip_{i:02d}.mp4"
                make_clip(source, start, length, out)
                made.append(out)
                progress.progress(i / max(1, len(starts)))
            st.session_state["made_clips"] = [str(x) for x in made]
            st.session_state["video_title"] = info.get("title", "Video")
            st.success(f"{len(made)} clips created.")
        except Exception as e:
            st.error(f"Error: {e}")
            st.info("Some websites block downloading, require login, or do not permit automated access. Try a video file you have permission to use.")

clips_now = st.session_state.get("made_clips", [])
if clips_now:
    st.subheader("✂️ Created clips")
    st.caption("Review clips before publishing. Automatic posting is not enabled until each platform's official API credentials and permissions are configured.")
    st.markdown("**English audience checklist:** use accurate English captions, a strong opening hook, readable subtitles and relevant hashtags.")
    for i, item in enumerate(clips_now, 1):
        p = Path(item)
        with st.expander(f"Clip {i}: {p.name}", expanded=(i == 1)):
            st.video(str(p))
            st.download_button("Download clip", data=p.read_bytes(), file_name=p.name, mime="video/mp4", key=f"dl_{i}")
    st.divider()
    st.subheader("📤 Publishing status")
    st.warning("YouTube: OAuth setup required. Instagram: requires public video hosting + Meta Graph API permissions. TikTok: requires approved Content Posting API access. These are platform restrictions, not a switch this app can bypass.")
    st.caption("Never paste passwords or 2FA codes here. Use official OAuth/API credentials only.")
else:
    st.info("Paste a link or upload a video, accept the rights checkbox, then create clips.")
