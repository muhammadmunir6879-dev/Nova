import streamlit as st
import subprocess, tempfile, re, requests, zipfile, os, stat, sys, time, secrets, sqlite3
from pathlib import Path
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from faster_whisper import WhisperModel
from streamlit_local_storage import LocalStorage

st.set_page_config(page_title="NOVA AI Studio", page_icon="🚀", layout="wide")
st.markdown("""<style>
:root{--nova-accent:#a3e635;--nova-cyan:#22d3ee;--nova-panel:rgba(17,25,43,.78)}
.stApp{background:radial-gradient(ellipse at 12% 0%,rgba(34,211,238,.13),transparent 32%),radial-gradient(ellipse at 88% 8%,rgba(139,92,246,.18),transparent 34%),linear-gradient(145deg,#070b14 0%,#101827 52%,#090d19 100%);color:#edf4ff}
.block-container{max-width:1120px;padding-top:1.4rem;padding-bottom:3rem}
.nova{font-size:clamp(2rem,5vw,3.15rem);font-weight:950;letter-spacing:.13em;line-height:1.1;background:linear-gradient(90deg,#d9f99d,#67e8f9 52%,#c4b5fd);-webkit-background-clip:text;background-clip:text;color:transparent;text-shadow:0 8px 35px rgba(34,211,238,.12)}
.nova-sub{color:#a9b8d0;font-size:.96rem;margin:.55rem 0 1.25rem}
.nova-hero{padding:1.35rem 1.45rem;border:1px solid rgba(148,163,184,.2);border-radius:22px;background:linear-gradient(115deg,rgba(15,31,49,.92),rgba(29,25,55,.78));box-shadow:0 18px 55px rgba(0,0,0,.25);margin-bottom:1.1rem}
[data-testid="stSidebar"]{background:linear-gradient(180deg,#101b2d,#111326);border-right:1px solid rgba(148,163,184,.16)}
[data-testid="stVerticalBlockBorderWrapper"]{border-color:rgba(148,163,184,.18)!important;border-radius:16px}
div.stButton>button,div.stDownloadButton>button{border:1px solid rgba(163,230,53,.38);border-radius:13px;min-height:2.85rem;font-weight:750;background:linear-gradient(110deg,rgba(132,204,22,.17),rgba(34,211,238,.12));color:#f3f8ff;transition:all .18s ease}
div.stButton>button:hover,div.stDownloadButton>button:hover{border-color:#a3e635;color:#d9f99d;transform:translateY(-1px);box-shadow:0 8px 24px rgba(34,211,238,.12)}
div[data-baseweb="input"]>div,div[data-baseweb="select"]>div,div[data-baseweb="textarea"]>div{background:rgba(8,15,29,.8);border-color:rgba(148,163,184,.25);border-radius:11px}
.stSlider [data-baseweb="slider"]{padding-top:.6rem}
h2,h3{letter-spacing:.01em;color:#e4efff}
p,li,label{color:#d2dced}
[data-testid="stMetric"]{background:rgba(15,23,42,.55);padding:12px 15px;border:1px solid rgba(148,163,184,.16);border-radius:14px}
hr{border-color:rgba(148,163,184,.18)}
</style><div class="nova-hero"><div class="nova">NOVA AI STUDIO</div><div class="nova-sub">YOUR VIDEO → VIRAL CLIPS WORKSPACE &nbsp; • &nbsp; Create · Caption · Schedule</div></div>""",unsafe_allow_html=True)

WORK=Path(tempfile.gettempdir())/"nova_ai"
WORK.mkdir(exist_ok=True)
CACHE=Path.home()/".cache"/"nova"
CACHE.mkdir(parents=True,exist_ok=True)
# Local history survives Streamlit reruns; hosted-container resets may erase it.
DATA_DIR=Path(os.environ.get("NOVA_DATA_DIR",str(Path.home()/".nova_data")))
DATA_DIR.mkdir(parents=True,exist_ok=True)
DB_PATH=DATA_DIR/"history.sqlite3"

def db():
    conn=sqlite3.connect(DB_PATH,timeout=30)
    conn.row_factory=sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS history(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        event TEXT NOT NULL,
        status TEXT NOT NULL,
        source TEXT,
        filename TEXT,
        details TEXT
    )""")
    conn.commit()
    return conn

def log_event(event,status,source="",filename="",details=""):
    try:
        with db() as conn:
            conn.execute("INSERT INTO history(created_at,event,status,source,filename,details) VALUES(?,?,?,?,?,?)",
                (datetime.now(timezone.utc).isoformat(),event,status,source,filename,str(details)[:2000]))
    except Exception as exc:
        st.warning("History save issue: "+str(exc)[:200])

def show_history():
    st.subheader("04  ·  ACTIVITY HISTORY")
    try:
        with db() as conn:
            rows=conn.execute("SELECT * FROM history ORDER BY id DESC LIMIT 100").fetchall()
        if not rows:
            st.info("Abhi koi activity record nahi. Pehli video process karne ke baad history yahan dikhegi.")
        else:
            for row in rows:
                when=row["created_at"].replace("T"," ")[:19]+" UTC"
                with st.expander(f"{when} · {row['event']} · {row['status']}"):
                    st.write("Source:",row["source"] or "—")
                    st.write("File:",row["filename"] or "—")
                    if row["details"]: st.caption(row["details"])
    except Exception as exc:
        st.error("History read failed: "+str(exc)[:300])

with st.sidebar:
    st.header("⚙️ Clip settings")
    clip_count=st.slider("Clips to create (daily target per account)",1,10,10)
    clip_seconds=st.select_slider("Clip duration",options=[30,40,45,50,60],value=45)
    whisper_size=st.selectbox("Speech AI model",["tiny","base","small"])
    burn_subtitles=st.toggle("Burn subtitles",True)
    st.divider()
    st.subheader("📲 Social accounts")
    st.caption("Free publishing through your own Buffer account.")

BUFFER_API_URL="https://api.buffer.com"
BUFFER_UPLOAD_URL="https://uploads.buffer.com/uploads"

# Store the Buffer key in this browser so it survives page refreshes.
# It is not written to the GitHub repository.
try:
    nova_local_storage=LocalStorage()
    if "nova_buffer_token" not in st.session_state:
        saved_buffer_key=nova_local_storage.getItem("nova_buffer_token",key="nova_buffer_token_load")
        if isinstance(saved_buffer_key,str) and saved_buffer_key.strip():
            st.session_state["nova_buffer_token"]=saved_buffer_key.strip()
except Exception:
    nova_local_storage=None

def buffer_graphql(token, query):
    response=requests.post(BUFFER_API_URL,headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},json={"query":query},timeout=60)
    response.raise_for_status()
    payload=response.json()
    if payload.get("errors"):
        raise RuntimeError("; ".join(str(x.get("message","Buffer API error")) for x in payload["errors"]))
    return payload.get("data",{})

def buffer_upload_video(token, organization_id, path):
    size=Path(path).stat().st_size
    if size>100*1024*1024:
        raise RuntimeError("Buffer ke simple upload ki 100 MB limit hai. Is clip ko compress karke dobara try karein.")
    import base64
    filename=Path(path).name
    metadata="filename "+base64.b64encode(filename.encode()).decode()+",organizationId "+base64.b64encode(organization_id.encode()).decode()
    with open(path,"rb") as video:
        response=requests.post(BUFFER_UPLOAD_URL,headers={"Authorization":"Bearer "+token,"Tus-Resumable":"1.0.0","Content-Type":"application/offset+octet-stream","Upload-Length":str(size),"Upload-Metadata":metadata},data=video,timeout=240)
    response.raise_for_status()
    asset=response.json()
    if not asset.get("id") or asset.get("status")!="ready":
        raise RuntimeError("Buffer video upload abhi ready nahi hua: "+str(asset)[:350])
    return asset

st.subheader("01  ·  VIDEO SOURCE")
source=st.radio("Choose source",["Upload from phone","YouTube URL","Direct video URL"],horizontal=True)
uploaded=st.file_uploader("Select a video from your phone",type=["mp4","mov","mkv","webm"]) if source=="Upload from phone" else None
youtube_url=st.text_input("Paste YouTube URL") if source=="YouTube URL" else ""
direct_video_url=st.text_input("Paste a direct MP4/MOV video file URL") if source=="Direct video URL" else ""
if source=="YouTube URL":
    st.caption("Only use videos you own or have permission to reuse. YouTube may block cloud-hosted downloads with bot checks or HTTP 403; download your own video through YouTube Studio and upload it here if blocked.")
if source=="Direct video URL":
    st.caption("Use a direct downloadable video-file URL, not a normal webpage link.")

def run_cmd(args,timeout=900):
    p=subprocess.run(args,capture_output=True,text=True,timeout=timeout)
    if p.returncode:
        raise RuntimeError((p.stderr or p.stdout or "Command failed")[-2400:])
    return p.stdout

def ensure_deno():
    deno=CACHE/"deno"
    if deno.exists() and os.access(deno,os.X_OK):
        return deno
    url="https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip"
    archive=CACHE/"deno.zip"
    try:
        with requests.get(url,stream=True,timeout=90) as response:
            response.raise_for_status()
            with open(archive,"wb") as f:
                for chunk in response.iter_content(1024*1024):
                    if chunk: f.write(chunk)
        with zipfile.ZipFile(archive) as z:
            member=next((x for x in z.namelist() if x.endswith("/deno") or x=="deno"),None)
            if not member: raise RuntimeError("Deno binary missing from download.")
            deno.write_bytes(z.read(member))
        deno.chmod(deno.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        archive.unlink(missing_ok=True)
        return deno
    except Exception as e:
        raise RuntimeError("NOVA could not install the YouTube JavaScript runtime (Deno). Use phone upload or retry later. Details: "+str(e)[:500])

def get_source():
    src=WORK/"nova_input.mp4"
    if uploaded is not None:
        src.write_bytes(uploaded.getbuffer())
        return src
    if source=="Direct video URL":
        if not direct_video_url.strip(): raise RuntimeError("Paste a direct video file URL.")
        try:
            with requests.get(direct_video_url.strip(),stream=True,timeout=(20,120),headers={"User-Agent":"NOVA-AI/1.0"}) as response:
                response.raise_for_status()
                if "text/html" in response.headers.get("Content-Type","").lower():
                    raise RuntimeError("This is a webpage link, not a direct video file URL.")
                with open(src,"wb") as output:
                    for chunk in response.iter_content(1024*1024):
                        if chunk: output.write(chunk)
            if src.stat().st_size<10000: raise RuntimeError("Downloaded file is empty or too small.")
            return src
        except Exception as e:
            src.unlink(missing_ok=True)
            raise RuntimeError("Direct video download failed: "+str(e))
    if not youtube_url.strip():
        raise RuntimeError("Please upload a video or paste a YouTube URL.")
    deno=ensure_deno()
    base=[sys.executable,"-m","yt_dlp","--no-playlist","--newline","--js-runtimes",f"deno:{deno}","--remote-components","ejs:github","-f","bv*[height<=1080]+ba/b[height<=1080]","--merge-output-format","mp4","-o",str(src)]
    attempts=[base+[youtube_url.strip()],base+["--extractor-args","youtube:player_client=android,web",youtube_url.strip()]]
    errors=[]
    for args in attempts:
        try:
            run_cmd(args,timeout=600)
            if src.exists() and src.stat().st_size>10000: return src
            candidates=list(WORK.glob("nova_input.*"))
            if candidates:
                candidates[0].replace(src)
                return src
        except Exception as e:
            errors.append(str(e))
            src.unlink(missing_ok=True)
    detail=" ".join(errors)[-1500:]
    if "403" in detail or "Forbidden" in detail or "not a bot" in detail.lower() or "sign in to confirm" in detail.lower():
        raise RuntimeError("YouTube ne NOVA ke cloud server ko bot-check / HTTP 403 ki wajah se block kiya. Iska koi YouTube API key ya normal code switch guaranteed fix nahi karta. Apni ya licensed video ko YouTube Studio se phone mein save/export karke 'Upload from phone' se upload karo. Technical details log mein hide kar di gayi hain.")
    raise RuntimeError("YouTube download failed. Check the link and try phone upload. "+detail)

def timecode(t):
    ms=int((t-int(t))*1000); h=int(t//3600); m=int(t%3600//60); s=int(t%60)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

def generate_metadata(transcript):
    clean=re.sub(r"\s+"," ",transcript).strip()
    first=re.split(r"(?<=[.!?])\s+",clean)[0] if clean else "Best moments"
    title=" ".join(first.split()[:10]).strip(" .!?") or "Best moments"
    words=re.findall(r"[A-Za-z]{4,}",clean.lower())
    stop={"this","that","with","from","have","what","when","were","they","them","then","your","about","there","their","would","could","should","because","really","just","like","know","think"}
    counts={}
    for word in words:
        if word not in stop: counts[word]=counts.get(word,0)+1
    tags=["#shorts","#viral"]
    for word,count in sorted(counts.items(),key=lambda x:(-x[1],x[0])):
        tag="#"+word
        if tag not in tags: tags.append(tag)
        if len(tags)>=5: break
    return title,tags

def create_clips(src):
    duration=float(run_cmd(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",str(src)]).strip())
    if duration<15: raise RuntimeError("Video is too short; use at least 15 seconds.")
    model=WhisperModel(whisper_size,device="cpu",compute_type="int8")
    try:
        raw_segments, info = model.transcribe(str(src),vad_filter=True,beam_size=3)
        segments=[{"start":float(x.start),"end":float(x.end),"text":x.text.strip()} for x in raw_segments if x.end>x.start and x.text.strip()]
    except IndexError:
        # Retry with the most compatible Whisper decoding path if a decoder edge case occurs.
        model=WhisperModel("tiny",device="cpu",compute_type="int8")
        raw_segments, info = model.transcribe(str(src),vad_filter=False,beam_size=1,condition_on_previous_text=False)
        segments=[{"start":float(x.start),"end":float(x.end),"text":x.text.strip()} for x in raw_segments if x.end>x.start and x.text.strip()]
    if not segments:
        raise RuntimeError("Speech recognition returned no usable segments. Try another video or choose the tiny speech model.")
    keywords=["why","how","secret","mistake","never","best","worst","truth","crazy","amazing","important","actually","imagine","wait","look","because","money","life"]
    ranked=[]
    step=max(8,clip_seconds//4)
    for start in range(0,max(1,int(duration-clip_seconds)+1),step):
        end=min(duration,start+clip_seconds)
        text=" ".join(x["text"] for x in segments if x["end"]>start and x["start"]<end)
        count=len(text.split())
        if count<12: continue
        hits=sum(1 for word in keywords if re.search(r"\b"+re.escape(word)+r"\b",text.lower()))
        hook_hits=sum(1 for word in ["wait","look","imagine","actually","secret","why","how","never","truth","crazy","shocking"] if re.search(r"\b"+word+r"\b",text.lower()))
        punch=sum(1 for mark in ["?","!"] if mark in text)
        score=count/max(1,end-start)*10+hits*1.1+hook_hits*.65+punch*.25+min(count,100)*.015
        ranked.append((score,start,end,text))
    ranked.sort(reverse=True)
    selected=[]
    for item in ranked:
        _,a,b,_=item
        if all(b<=x[1] or a>=x[2] for x in selected): selected.append(item)
        if len(selected)>=clip_count: break
    if not selected: raise RuntimeError("No speech-rich moments found. Try a longer video.")
    result=[]
    for i,(_,start,end,transcript) in enumerate(sorted(selected,key=lambda x:x[1]),1):
        out=WORK/f"NOVA_clip_{i:02}.mp4"
        vf="scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1"
        args=["ffmpeg","-y","-ss",str(start),"-i",str(src),"-t",str(end-start),"-vf",vf]
        if burn_subtitles:
            lines=[]; idx=1
            for seg in segments:
                a=max(start,seg["start"]); b=min(end,seg["end"])
                if b>a:
                    lines.extend([str(idx),f"{timecode(a-start)} --> {timecode(b-start)}",seg["text"],""]); idx+=1
            srt=WORK/f"nova_{i:02}.srt"; srt.write_text("\n".join(lines),encoding="utf-8")
            escaped=str(srt).replace("\\","/").replace(":","\\:")
            vf_index=args.index("-vf")+1
            args[vf_index]+=",subtitles='"+escaped+"':force_style='FontSize=16,Outline=2,Alignment=2,MarginV=110'"
        args += ["-c:v","libx264","-preset","veryfast","-crf","22","-c:a","aac","-b:a","160k","-af","loudnorm=I=-16:TP=-1.5:LRA=11","-movflags","+faststart",str(out)]
        run_cmd(args,timeout=900)
        result.append((out,start,end,transcript))
    return result

if st.button("🚀 Generate clips",type="primary",use_container_width=True):
    job_id=None
    try:
        if source=="Upload from phone" and uploaded is None:
            st.error("Choose a video from your phone first.")
        else:
            filename=uploaded.name if uploaded is not None else (youtube_url.strip() if source=="YouTube URL" else direct_video_url.strip())
            log_event("Video received","STARTED",source,filename,"Processing requested from NOVA dashboard.")
            with st.spinner("NOVA is loading video, transcribing speech and creating clips…"):
                for f in WORK.glob("NOVA_clip_*"): f.unlink(missing_ok=True)
                src=get_source()
                with db() as conn:
                    cur=conn.execute("INSERT INTO history(created_at,event,status,source,filename,details) VALUES(?,?,?,?,?,?)",
                        (datetime.now(timezone.utc).isoformat(),"Clip generation","PROCESSING",source,Path(src).name,f"Input size: {src.stat().st_size} bytes"))
                    job_id=cur.lastrowid
                clips=create_clips(src)
                st.session_state["nova_clips"]=[(str(p),a,b,t) for p,a,b,t in clips]
                with db() as conn:
                    conn.execute("UPDATE history SET status='SUCCESS',details=? WHERE id=?",(f"{len(clips)} clips generated.",job_id))
                log_event("Clip generation","SUCCESS",source,Path(src).name,f"{len(clips)} clips generated.")
            st.success(f"{len(clips)} clips created successfully.")
    except subprocess.TimeoutExpired as e:
        if job_id:
            with db() as conn: conn.execute("UPDATE history SET status='FAILED',details=? WHERE id=?",(f"Timeout: {e}",job_id))
        log_event("Clip generation","FAILED",source,"",f"Timeout: {e}")
        st.error("Video processing took too long on free hosting. Try a shorter video.")
    except Exception as e:
        if job_id:
            with db() as conn: conn.execute("UPDATE history SET status='FAILED',details=? WHERE id=?",(str(e)[:1500],job_id))
        log_event("Clip generation","FAILED",source,"",str(e))
        st.error("NOVA processing failed safely: "+str(e)[:500])
        with st.expander("Technical details for NOVA repair"):
            st.exception(e)

clips=st.session_state.get("nova_clips",[])
if clips:
    st.subheader("02  ·  YOUR GENERATED CLIPS")
    for i,(path,start,end,transcript) in enumerate(clips,1):
        left,right=st.columns([1,2])
        with left:
            st.video(path)
            st.download_button(f"⬇️ Download clip {i}",Path(path).read_bytes(),file_name=f"NOVA_clip_{i}.mp4",mime="video/mp4",use_container_width=True)
        with right:
            st.markdown(f"**Clip {i} · {int(start)}s–{int(end)}s**")
            title,tags=generate_metadata(transcript)
            st.markdown(f"**Auto title suggestion:** {title}")
            st.caption("Auto hashtag suggestions: "+" ".join(tags))
            st.text_input("Edit hashtags for this clip",value=" ".join(tags),key=f"nova_clip_tags_{i}",help="Hashtags yahan add, remove ya edit karein. Example: #viral #funny #movieclips")
            st.write(transcript[:700])

st.subheader("03  ·  SOCIAL PUBLISHING")
st.markdown("**Free publishing with Buffer** — TikTok, Instagram aur X ko Buffer mein connect karein, phir NOVA se clips schedule karein.")
st.caption("Buffer Free: maximum 3 social channels aur har channel par ek waqt mein 10 scheduled posts. Published post ke baad queue slot dobara khali ho jata hai.")
buffer_token=st.text_input("Buffer API key",type="password",value=st.session_state.get("nova_buffer_token",""),help="Key is device ke browser mein save ki ja sakti hai. Chat ya public jagah share na karein.")
save_col,remove_col=st.columns(2)
with save_col:
    if st.button("💾 Save key on this device",use_container_width=True,disabled=not buffer_token.strip()):
        try:
            if nova_local_storage is None: raise RuntimeError("Browser storage load nahi hui. Page refresh karke dobara try karein.")
            nova_local_storage.setItem("nova_buffer_token",buffer_token.strip())
            st.session_state["nova_buffer_token"]=buffer_token.strip()
            st.success("API key is browser mein save kar di gayi. Refresh ke baad bhi available honi chahiye.")
        except Exception as e: st.error("Key save nahi hui: "+str(e)[:300])
with remove_col:
    if st.button("🗑️ Forget saved key",use_container_width=True):
        try:
            if nova_local_storage is not None: nova_local_storage.deleteItem("nova_buffer_token",key="nova_buffer_token_delete")
            st.session_state.pop("nova_buffer_token",None)
            st.session_state.pop("nova_buffer_org",None)
            st.session_state.pop("nova_buffer_channels",None)
            st.rerun()
        except Exception as e: st.error("Saved key remove nahi hui: "+str(e)[:250])
if st.button("🔐 Connect Buffer & detect accounts",type="primary",use_container_width=True,disabled=not buffer_token.strip()):
    try:
        account_data=buffer_graphql(buffer_token.strip(),"query { account { organizations { id name } } }")
        organizations=(account_data.get("account") or {}).get("organizations") or []
        if not organizations: raise RuntimeError("Buffer account mein organization nahi mili.")
        org=organizations[0]
        channel_data=buffer_graphql(buffer_token.strip(),f'query {{ channels(input: {{ organizationId: "{org["id"]}" }}) {{ id name service type hasActiveMemberDevice }} }}')
        channels=channel_data.get("channels") or []
        st.session_state["nova_buffer_token"]=buffer_token.strip()
        if nova_local_storage is not None:
            nova_local_storage.setItem("nova_buffer_token",buffer_token.strip())
        st.session_state["nova_buffer_org"]=org
        st.session_state["nova_buffer_channels"]=channels
        st.success(f"Buffer connected: {len(channels)} channel(s) found.")
    except Exception as e:
        st.error("Buffer connection failed: "+str(e)[:500])
token=st.session_state.get("nova_buffer_token","")
channels=st.session_state.get("nova_buffer_channels",[])
org=st.session_state.get("nova_buffer_org",{})
if token and channels:
    if st.button("🔄 Refresh Buffer accounts"):
        try:
            account_data=buffer_graphql(token,"query { account { organizations { id name } } }")
            organizations=(account_data.get("account") or {}).get("organizations") or []
            org=organizations[0]
            channel_data=buffer_graphql(token,f'query {{ channels(input: {{ organizationId: "{org["id"]}" }}) {{ id name service type hasActiveMemberDevice }} }}')
            st.session_state["nova_buffer_org"]=org
            st.session_state["nova_buffer_channels"]=channel_data.get("channels") or []
            st.rerun()
        except Exception as e: st.error("Refresh failed: "+str(e)[:400])
    def buffer_platform(ch):
        service=str(ch.get("service","")).lower()
        if service in ("twitter","x"): return "X"
        if service=="instagram": return "Instagram"
        if service in ("tiktok","tik_tok"): return "TikTok"
        return service.title()
    wanted=[c for c in channels if buffer_platform(c) in ("TikTok","Instagram","X")]
    choices={f'{buffer_platform(c)} — {c.get("name") or c["id"]}':c for c in wanted}
    if not choices:
        st.warning("Buffer mein TikTok, Instagram ya X channel abhi connect nahi. Buffer dashboard mein accounts connect karke refresh karein.")
    else:
        selected=st.multiselect("Select publishing accounts",list(choices.keys()),default=list(choices.keys()))
        caption=st.text_area("Caption", "Best moments 🔥 #viral #reels #shorts")
        target_timezone=st.selectbox("Audience timezone",["Europe/London","America/New_York","America/Toronto","America/Vancouver"],index=1)
        custom_hashtags=st.text_input("Extra hashtags",placeholder="#viral #funny #movieclips")
        st.caption("Instagram personal profiles ko Buffer reminder bhej sakta hai; Business/Creator profiles aur TikTok par automatic publishing account permissions par depend karti hai.")
        if st.button("📅 Schedule clips in Buffer",type="primary",disabled=(not selected or not clips),use_container_width=True):
            try:
                chosen=[choices[x] for x in selected]
                local_now=datetime.now(ZoneInfo(target_timezone))
                slots=[(9,0),(10,30),(12,0),(13,30),(15,0),(16,30),(18,0),(19,30),(20,30),(21,30)]
                next_slots=[]; day=local_now.date()
                while len(next_slots)<len(clips):
                    for hour,minute in slots:
                        candidate=datetime(day.year,day.month,day.day,hour,minute,tzinfo=ZoneInfo(target_timezone))
                        if candidate>local_now:
                            next_slots.append(candidate)
                            if len(next_slots)>=len(clips): break
                    day+=timedelta(days=1)
                progress=st.progress(0); total=len(clips)*len(chosen); done=0
                for i,(path,clip_start,clip_end,transcript) in enumerate(clips):
                    asset=buffer_upload_video(token,org["id"],path)
                    for channel in chosen:
                        service=str(channel.get("service","")).lower()
                        is_ig_personal=service=="instagram" and str(channel.get("type","")).lower()=="profile"
                        scheduling="notification" if is_ig_personal else "automatic"
                        title,tags=generate_metadata(transcript)
                        edited_tags=st.session_state.get(f"nova_clip_tags_{i+1}"," ".join(tags))
                        extra_tags=" ".join(re.findall(r"#[A-Za-z0-9_]+",edited_tags+" "+custom_hashtags))
                        post_text=(title+"\n\n"+caption+"\n\n"+extra_tags).strip()
                        due=next_slots[i].astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00","Z")
                        mutation=f'''mutation CreateNOVAClip {{
                          createPost(input: {{
                            text: {__import__("json").dumps(post_text[:2000])}
                            channelId: "{channel["id"]}"
                            schedulingType: {scheduling}
                            mode: customScheduled
                            dueAt: "{due}"
                            assets: [{{ video: {{ id: "{asset["id"]}" }} }}]
                          }}) {{
                            ... on PostActionSuccess {{ post {{ id dueAt }} }}
                            ... on MutationError {{ message }}
                          }}
                        }}'''
                        result=buffer_graphql(token,mutation).get("createPost") or {}
                        if result.get("message"): raise RuntimeError(result["message"])
                        if not result.get("post"): raise RuntimeError("Buffer ne scheduled post confirmation return nahi ki.")
                        done+=1; progress.progress(done/total)
                st.success(f"{done} post(s) Buffer queue mein schedule ho gaye. App band hone ke baad bhi Buffer scheduled time par publish karega (agar platform automatic publishing allow karta ho).")
            except Exception as e:
                st.error("Scheduling ruk gayi: "+str(e)[:600])
    if st.button("Disconnect Buffer from this session"):
        for key in ("nova_buffer_token","nova_buffer_org","nova_buffer_channels"):
            st.session_state.pop(key,None)
        st.rerun()
elif token:
    st.info("Buffer key saved for this session. Tap Connect Buffer & detect accounts to load channels.")
else:
    st.info("Pehle Buffer par free account banayein aur API key create karein. API key ko NOVA ke is box mein paste karein. Required permissions: account:read, posts:write, assets:write. Agar key mein assets:write missing ho to nayi key banayein.")

show_history()

st.divider()
st.caption("Important: viral selection is an estimate, not a guarantee. Some YouTube links return HTTP 403 from cloud hosting even after runtime setup; upload the video from your phone in that case. Platform posting permissions and formats depend on your connected account.")
