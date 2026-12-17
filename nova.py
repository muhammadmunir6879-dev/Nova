import streamlit as st
import subprocess, tempfile, re, requests
from pathlib import Path
from datetime import datetime, timedelta
from faster_whisper import WhisperModel

st.set_page_config(page_title="NOVA AI Studio", page_icon="🚀", layout="wide")
st.markdown("""<style>
.stApp{background:linear-gradient(135deg,#080d18,#111827 55%,#15102a);color:#f8fafc}
.block-container{max-width:1000px;padding-top:1rem}
.nova{font-size:2.2rem;font-weight:900;letter-spacing:.08em;color:#c4f135}
div.stButton>button{border-radius:12px;min-height:3rem;font-weight:700}
</style><div class="nova">NOVA AI STUDIO</div><p>Long video → AI moments → vertical clips → scheduled publishing</p>""",unsafe_allow_html=True)

WORK=Path(tempfile.gettempdir())/"nova_work"
WORK.mkdir(exist_ok=True)
with st.sidebar:
    st.header("Settings")
    n=st.slider("Clips to create",1,10,5)
    seconds=st.select_slider("Clip duration",options=[30,40,45,50,60],value=45)
    model_name=st.selectbox("Speech model",["tiny","base","small"])
    subtitles=st.toggle("Burn subtitles",True)
    st.divider()
    st.subheader("Postiz")
    api_key=st.text_input("Postiz API key",type="password")
    api_url=st.text_input("API URL", "https://api.postiz.com/public/v1")

source=st.radio("Video source",["Upload from phone","YouTube URL"],horizontal=True)
upload=None
url=""
if source=="Upload from phone":
    upload=st.file_uploader("Choose video",type=["mp4","mov","mkv","webm"])
else:
    url=st.text_input("YouTube link")
    st.caption("Only use videos you own or have permission to download and republish.")

def cmd(args):
    p=subprocess.run(args,capture_output=True,text=True)
    if p.returncode: raise RuntimeError((p.stderr or p.stdout)[-1800:])
    return p.stdout

def get_source():
    src=WORK/"input.mp4"
    if upload:
        src.write_bytes(upload.getbuffer()); return src
    if url.strip():
        cmd(["yt-dlp","--no-playlist","-f","bv*[height<=1080]+ba/b[height<=1080]","--merge-output-format","mp4","-o",str(src),url.strip()])
        if not src.exists():
            files=list(WORK.glob("input.*"))
            if not files: raise RuntimeError("Download failed; check URL and permissions.")
            files[0].replace(src)
        return src
    raise RuntimeError("Upload a video or paste a YouTube URL.")

def stamp(t):
    ms=int((t-int(t))*1000); h=int(t//3600); m=int(t%3600//60); s=int(t%60)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

def make_clips(src):
    dur=float(cmd(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",str(src)]).strip())
    model=WhisperModel(model_name,device="cpu",compute_type="int8")
    segs=[{"start":float(x.start),"end":float(x.end),"text":x.text.strip()} for x in model.transcribe(str(src),vad_filter=True,beam_size=3)[0]]
    if not segs: raise RuntimeError("No speech found. Try a video with clear dialogue.")
    keywords=["why","how","secret","mistake","never","best","worst","truth","crazy","amazing","important","actually","imagine","wait","look","because"]
    candidates=[]
    step=max(8,seconds//4)
    for start in range(0,max(1,int(dur-seconds)+1),step):
        end=min(dur,start+seconds)
        text=" ".join(x["text"] for x in segs if x["end"]>start and x["start"]<end)
        wc=len(text.split())
        if wc<12: continue
        score=wc/max(1,end-start)*10+sum(bool(re.search(r"\\b"+re.escape(k)+r"\\b",text.lower())) for k in keywords)*.8
        candidates.append((score,start,end,text))
    candidates.sort(reverse=True)
    chosen=[]
    for item in candidates:
        _,a,b,_=item
        if all(b<=x[1] or a>=x[2] for x in chosen): chosen.append(item)
        if len(chosen)>=n: break
    if not chosen: raise RuntimeError("Could not find enough speech-rich moments.")
    outputs=[]
    for i,(_,a,b,txt) in enumerate(sorted(chosen,key=lambda x:x[1]),1):
        out=WORK/f"NOVA_clip_{i:02}.mp4"
        vf="scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1"
        args=["ffmpeg","-y","-ss",str(a),"-i",str(src),"-t",str(b-a),"-vf",vf]
        if subtitles:
            rows=[]; j=1
            for x in segs:
                aa=max(a,x["start"]); bb=min(b,x["end"])
                if bb>aa: rows += [str(j),f"{stamp(aa-a)} --> {stamp(bb-a)}",x["text"],""]; j+=1
            srt=WORK/f"clip_{i:02}.srt"; srt.write_text("\n".join(rows),encoding="utf-8")
            escaped=str(srt).replace("\\","/").replace(":","\\:")
            args[args.index(vf)+1]+=",subtitles='"+escaped+"':force_style='FontSize=16,Outline=2,Alignment=2,MarginV=110'"
        args += ["-c:v","libx264","-preset","veryfast","-crf","23","-c:a","aac","-b:a","128k","-movflags","+faststart",str(out)]
        cmd(args); outputs.append((out,a,b,txt))
    return outputs

if st.button("🚀 Generate clips",type="primary",use_container_width=True):
    try:
        for f in WORK.glob("*"):
            if f.is_file(): f.unlink()
        with st.spinner("NOVA is analyzing and editing your video…"):
            clips=make_clips(get_source())
        st.session_state["clips"]=[(str(p),a,b,t) for p,a,b,t in clips]
        st.success(f"{len(clips)} clips created.")
    except Exception as e: st.error(str(e))

clips=st.session_state.get("clips",[])
if clips:
    st.subheader("Your clips")
    for i,(p,a,b,txt) in enumerate(clips,1):
        left,right=st.columns([1,2])
        with left:
            st.video(p)
            st.download_button(f"Download clip {i}",Path(p).read_bytes(),file_name=f"NOVA_clip_{i}.mp4",mime="video/mp4")
        with right:
            st.write(f"Clip {i} · {int(a)}s–{int(b)}s")
            st.write(txt[:600])
    st.divider()
    st.subheader("Automatic publishing via Postiz")
    caption=st.text_input("Caption and hashtags","Best moments 🔥 #viral #shorts #reels")
    gap=st.selectbox("Time gap between clips",["2 hours","4 hours","6 hours","12 hours","24 hours"],index=1)
    if st.button("Load connected social channels"):
        try:
            if not api_key: st.error("Add your Postiz API key in the sidebar.")
            else:
                r=requests.get(api_url.rstrip("/")+"/integrations",headers={"Authorization":api_key},timeout=30); r.raise_for_status()
                data=r.json(); data=data if isinstance(data,list) else data.get("integrations",data.get("data",[]))
                st.session_state["channels"]={f"{x.get('name',x.get('identifier','Channel'))} ({x.get('identifier','')})":x for x in data}
        except Exception as e: st.error(f"Postiz connection failed: {e}")
    channels=st.session_state.get("channels",{})
    if channels:
        selected=st.multiselect("Choose accounts",list(channels))
        if st.button("Confirm and schedule",type="primary",disabled=not selected):
            try:
                chosen=[channels[x] for x in selected]
                base=datetime.now().astimezone()+timedelta(minutes=15)
                for i,(p,a,b,txt) in enumerate(clips):
                    with open(p,"rb") as f:
                        up=requests.post(api_url.rstrip("/")+"/upload",headers={"Authorization":api_key},files={"file":(Path(p).name,f,"video/mp4")},timeout=180)
                    up.raise_for_status(); media=up.json()
                    if isinstance(media,list): media=media[0]
                    for ch in chosen:
                        ident=str(ch.get("identifier","")).lower()
                        platform="tiktok" if "tiktok" in ident else "instagram" if "instagram" in ident else "youtube" if "youtube" in ident else ident
                        payload={"type":"schedule","date":(base+timedelta(hours=int(gap.split()[0])*i)).isoformat(),"posts":[{"integration":{"id":ch["id"]},"value":[{"content":caption+"\n\n"+txt[:180],"media":[{"id":media.get("id"),"path":media["path"]}]}],"settings":{"__type":platform}}]}
                        r=requests.post(api_url.rstrip("/")+"/posts",headers={"Authorization":api_key,"Content-Type":"application/json"},json=payload,timeout=60); r.raise_for_status()
                st.success("Schedule requests sent. Check the Postiz calendar to confirm each post.")
            except Exception as e: st.error(f"Scheduling failed: {e}")

st.caption("AI moment selection is heuristic, not a guarantee of viral reach. Use content you own or are licensed to republish. Hosting CPU and upload limits may apply.")
