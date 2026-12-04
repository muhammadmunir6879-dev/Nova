import streamlit as st
import pandas as pd
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

st.set_page_config(page_title="NOVA AI", page_icon="🤖", layout="wide")

st.title("🤖 NOVA AI Content Agent")
st.caption("YouTube + TikTok Content Dashboard")

st.sidebar.header("Posting Settings")
yt_shorts = st.sidebar.number_input("YouTube Shorts daily", 0, 50, 24)
yt_long = st.sidebar.number_input("YouTube Long daily", 0, 50, 24)
tiktok = st.sidebar.number_input("TikTok daily", 0, 50, 15)

st.subheader("📊 Daily Content Plan")

a, b, c = st.columns(3)
a.metric("YouTube Shorts", yt_shorts)
b.metric("YouTube Long", yt_long)
c.metric("TikTok Videos", tiktok)

st.divider()
st.subheader("🎬 Upload Your Video")

video = st.file_uploader(
    "Apni original ya permission wali video upload karo",
    type=["mp4", "mov", "m4v"]
)

if video:
    st.video(video)
    st.success("Video successfully selected!")

st.divider()
st.subheader("📝 Video Details")

platform = st.selectbox(
    "Platform",
    ["YouTube Shorts", "YouTube Long", "TikTok"]
)

title = st.text_input("Video Title")
description = st.text_area("Description")
hashtags = st.text_input("Hashtags", "#viral #shorts #trending")

if st.button("Save Video Details"):
    if title.strip():
        st.session_state["saved"] = {
            "Platform": platform,
            "Title": title,
            "Description": description,
            "Hashtags": hashtags
        }
        st.success("Video details saved!")
    else:
        st.warning("Pehle title likho.")

st.divider()
st.subheader("📅 Pakistan Time Posting Schedule")

now = datetime.now(ZoneInfo("Asia/Karachi"))
rows = []

plans = [
    ("YouTube Shorts", yt_shorts),
    ("YouTube Long", yt_long),
    ("TikTok", tiktok)
]

for name, count in plans:
    for i in range(count):
        slot = now + timedelta(minutes=30 * i)
        rows.append({
            "Platform": name,
            "Pakistan Time": slot.strftime("%Y-%m-%d %I:%M %p")
        })

df = pd.DataFrame(rows)
st.dataframe(df, use_container_width=True)

if not df.empty:
    st.download_button(
        "Download Posting Schedule CSV",
        df.to_csv(index=False).encode("utf-8"),
        "nova_schedule.csv",
        "text/csv"
    )

st.caption("NOVA AI — Version 1.0 | Upload only content you own or have permission to use.")
