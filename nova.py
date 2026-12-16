import streamlit as st
import tempfile, subprocess, shutil, re
from pathlib import Path
import imageio_ffmpeg

st.set_page_config(page_title="NOVA AI Clip Bot", page_icon="🎬", layout="wide")
st.title("🎬 NOVA AI Clip Bot")
st.write("Long video se vertical short clips banayein.")
st.warning("Sirf woh videos use karein jinhein edit aur publish karne ki ijazat aap ke paas ho. Is version mein social media par automatic upload shamil nahi.")
def ffmpeg():
    return imageio_ffmpeg.get_ffmpeg_exe()
def run(cmd):
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode:
        raise RuntimeError(p.stderr[-1800:])
uploaded = st.file_uploader("Video upload karein", type=["mp4","mov","mkv","webm"])
url = st.text_input("Ya public video URL paste karein")
clip_len = st.slider("Har clip ki length (seconds)", 15, 60, 30)
count = st.slider("Clips ki tadaad", 1, 20, 5)
if st.button("Create clips", type="primary"):
    if not uploaded and not url.strip():
        st.error("Pehle video upload karein ya URL paste karein.")
        st.stop()
    work = Path(tempfile.mkdtemp(prefix="nova_"))
    try:
        if uploaded:
            source = work / ("source" + Path(uploaded.name).suffix)
            source.write_bytes(uploaded.getbuffer())
        else:
            import yt_dlp
            # YouTube now requires JavaScript challenge solving for many videos.
            # nodejs is installed by Streamlit from packages.txt; yt-dlp-ejs is
            # installed through the default extra and its scripts are fetched from GitHub.
            opts = {
                "outtmpl": str(work / "source.%(ext)s"),
                "format": "best/bestvideo*+bestaudio",
                "merge_output_format": "mp4",
                "noplaylist": True,
                "quiet": True,
                "no_warnings": False,
                "js_runtimes": {"node": {}},
                "remote_components": {"ejs:github"},
                "retries": 3,
                "fragment_retries": 3,
                "socket_timeout": 30
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.download([url.strip()])
            found = [p for p in work.glob("source.*") if p.is_file()]
            if not found:
                raise RuntimeError("URL se video nahi mili. Video file upload karke try karein.")
            source = found[0]
        probe = subprocess.run([ffmpeg(), "-i", str(source)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        m = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
        if not m:
            raise RuntimeError("Video duration read nahi ho saki. MP4 file try karein.")
        total = int(m.group(1))*3600 + int(m.group(2))*60 + float(m.group(3))
        if total < clip_len:
            raise RuntimeError("Video selected clip length se choti hai.")
        outdir = work / "clips"
        outdir.mkdir()
        starts = [max(0, (total-clip_len)*(i+0.5)/count) for i in range(count)]
        for i, start in enumerate(starts, 1):
            out = outdir / f"nova_clip_{i:02d}.mp4"
            run([ffmpeg(), "-y", "-ss", str(start), "-i", str(source), "-t", str(clip_len), "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out)])
            st.subheader(f"Clip {i}")
            st.video(str(out))
            st.download_button(f"Download clip {i}", out.read_bytes(), file_name=out.name, mime="video/mp4", key=f"clip{i}")
        st.success("Clips tayyar hain. Publish karne se pehle har clip check karein.")
    except Exception as e:
        message = str(e)
        if "Requested format is not available" in message or "challenge" in message.lower() or "javascript runtime" in message.lower():
            st.error("YouTube ne is cloud server ko video formats nahi diye. NOVA ab JavaScript challenge support ke sath try karti hai. Agar phir bhi yahi error aaye to YouTube ne cloud IP ko block kiya ho sakta hai; us surat mein video file upload karein.")
            st.caption("Technical detail: " + message[-900:])
        else:
            st.error(f"Error: {message}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
st.caption("Note: TikTok, Instagram aur YouTube auto-publishing ke liye official API approval aur account authorization chahiye.")
