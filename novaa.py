import streamlit as st
import pandas as pd
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
import subprocess, json, math, os

st.set_page_config(page_title="NOVA AI Automation", page_icon="🤖", layout="wide")

def video_duration(path):
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)]
    data = json.loads(subprocess.check_output(cmd, stderr=subprocess.STDOUT))
    return float(data["format"]["duration"])

def create_clips(source, outdir, clip_len, count, aspect):
    duration = video_duration(source)
    if duration < 5:
        raise ValueError("Video bohat choti hai.")
    count = max(1, min(int(count), int(math.ceil(duration / 5))))
    length = min(int(clip_len), max(5, int(duration / count)))
    if aspect == "9:16 vertical":
        vf = "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2"
    elif aspect == "1:1 square":
        vf = "scale=1080:1080:force_original_aspect_ratio=decrease,pad=1080:1080:(ow-iw)/2:(oh-ih)/2"
    else:
        vf = "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2"
    outputs = []
    for i in range(count):
        start = max(0, (duration - length) * i / max(count - 1, 1))
        out = outdir / f"nova_clip_{i+1:02d}.mp4"
        cmd = ["ffmpeg", "-y", "-ss", str(start), "-i", str(source), "-t", str(length),
               "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
               "-c:a", "aac", "-movflags", "+faststart", str(out)]
        subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        outputs.append(out)
    return outputs

def generate_metadata(topic, platform):
    topic = (topic or "New video").strip()
    api_key = st.secrets.get("OPENAI_API_KEY", os.getenv("OPENAI_API_KEY", ""))
    model = st.secrets.get("OPENAI_MODEL", os.getenv("OPENAI_MODEL", "gpt-6"))
    if api_key:
        try:
            from openai import OpenAI
            client = OpenAI(api_key=api_key)
            result = client.responses.create(
                model=model,
                input=f"Create concise English metadata for {platform}. Topic: {topic}. Return a title, description, and 3-5 relevant hashtags. Do not promise virality."
            )
            return {"title": topic[:90], "description": result.output_text.strip(), "hashtags": "#shorts #video"}
        except Exception as exc:
            st.warning(f"AI metadata service connect nahi hua; basic suggestion use ho rahi hai. Details: {exc}")
    return {
        "title": topic[:90],
        "description": f"Watch this video about {topic}. Subscribe for more original content.",
        "hashtags": "#shorts #video #trending"
    }

st.title("🤖 NOVA AI Automation")
st.caption("YouTube + TikTok content preparation dashboard")
st.warning("Sirf apni ya properly licensed videos use karein. Kisi channel ka public link reuse permission nahi hota.")
st.subheader("1. Source channel / video")
channel_url = st.text_input("Apne channel ka link (planning ke liye)")
st.caption("Is starter version mein channel URL se video download nahi hoti. Authorized video file upload karein.")
uploaded = st.file_uploader("Apni ya permission wali video upload karein", type=["mp4", "mov", "mkv", "webm"])

st.subheader("2. AI-assisted clip preparation")
clip_len = st.slider("Har clip ki length (seconds)", 15, 90, 45)
clip_count = st.slider("Clips ki tadaad", 1, 20, 5)
aspect = st.selectbox("Video format", ["9:16 vertical", "16:9 landscape", "1:1 square"])
if uploaded and st.button("Create video clips"):
    work = Path("nova_work")
    work.mkdir(exist_ok=True)
    source = work / uploaded.name
    source.write_bytes(uploaded.getbuffer())
    with st.spinner("Video clips ban rahi hain..."):
        try:
            clips = create_clips(source, work, clip_len, clip_count, aspect)
            st.success(f"{len(clips)} clips tayyar hain.")
            for clip in clips:
                st.video(str(clip))
                st.download_button(f"Download {clip.name}", clip.read_bytes(), clip.name, "video/mp4")
        except Exception as e:
            st.error(f"Clip creation error: {e}")
            st.info("FFmpeg installed hona zaroori hai.")

st.divider()
st.subheader("3. English title, description aur hashtags")
topic = st.text_input("Video ka topic / summary")
platform = st.selectbox("Platform", ["YouTube Shorts", "YouTube Long", "TikTok"])
if st.button("Generate title and hashtags"):
    metadata = generate_metadata(topic, platform)
    st.text_input("Suggested title", value=metadata["title"])
    st.text_area("Suggested description", value=metadata["description"])
    st.text_input("Suggested hashtags", value=metadata["hashtags"])

st.divider()
st.subheader("4. Pakistan-time posting schedule")
shorts = st.number_input("YouTube Shorts per day", 0, 50, 24)
longs = st.number_input("YouTube Long videos per day", 0, 50, 24)
tiktoks = st.number_input("TikTok videos per day", 0, 50, 15)
if st.button("Create posting schedule"):
    now = datetime.now(ZoneInfo("Asia/Karachi")).replace(second=0, microsecond=0)
    rows = []
    for name, amount in [("YouTube Shorts", int(shorts)), ("YouTube Long", int(longs)), ("TikTok", int(tiktoks))]:
        for i in range(amount):
            when = now + timedelta(minutes=(1440 * i / max(amount, 1)))
            rows.append({"Platform": name, "Pakistan time": when.strftime("%Y-%m-%d %I:%M %p")})
    df = pd.DataFrame(rows)
    if not df.empty:
        st.dataframe(df, use_container_width=True)
        st.download_button("Download schedule CSV", df.to_csv(index=False).encode("utf-8"), "nova_schedule.csv", "text/csv")

st.divider()
st.subheader("5. Automatic publishing")
st.info("YouTube/TikTok auto-upload abhi is file mein enabled nahi. Is ke liye developer API setup, private account authorization, platform approval aur upload quota zaroori hain. API keys kabhi GitHub par public mat karein.")
st.caption("NOVA starter build — viral views ki guarantee nahi. Channel link se unauthorized videos download/repost nahi ki jati.")
