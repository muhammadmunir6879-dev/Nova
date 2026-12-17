import streamlit as st
import subprocess, tempfile, re, requests, zipfile, os, stat, sys, time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from faster_whisper import WhisperModel

st.set_page_config(page_title="NOVA AI Studio", page_icon="🚀", layout="wide")
st.markdown("""<style>
.stApp{background:linear-gradient(135deg,#080d18,#111827 55%,#15102a);color:#f8fafc}
.block-container{max-width:1000px;padding-top:1rem;padding-bottom:3rem}
.nova{font-size:2.15rem;font-weight:900;letter-spacing:.08em;color:#c4f135}
div.stButton>button{border-radius:12px;min-height:3rem;font-weight:700}
</style><div class="nova">NOVA AI STUDIO</div><p>Upload / YouTube → AI clips → subtitles → social scheduling</p>""",unsafe_allow_html=True)

WORK=Path(tempfile.gettempdir())/"nova_ai"
WORK.mkdir(exist_ok=True)
CACHE=Path.home()/".cache"/"nova"
CACHE.mkdir(parents=True,exist_ok=True)

with st.sidebar:
    st.header("⚙️ Clip settings")
    clip_count=st.slider("Clips to create",1,10,5)
    clip_seconds=st.select_slider("Clip duration",options=[30,40,45,50,60],value=45)
    whisper_size=st.selectbox("Speech AI model",["tiny","base","small"])
    burn_subtitles=st.toggle("Burn subtitles",True)
    st.divider()
    st.subheader("📲 Social accounts")
    postiz_key=st.text_input("Postiz API key",type="password",help="Paste your key here. Never share it in chat.")
    postiz_url=st.text_input("Postiz API URL","https://api.postiz.com/public/v1")

st.subheader("1. Video source")
source=st.radio("Choose source",["Upload from phone","YouTube URL"],horizontal=True)
uploaded=st.file_uploader("Select a video from your phone",type=["mp4","mov","mkv","webm"]) if source=="Upload from phone" else None
youtube_url=st.text_input("Paste YouTube URL") if source=="YouTube URL" else ""
if source=="YouTube URL":
    st.caption("Only download videos you own or have permission to reuse. Some YouTube links may block cloud-server downloads (HTTP 403); phone upload is the reliable fallback.")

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
    if "403" in detail or "Forbidden" in detail:
        raise RuntimeError("YouTube ne Streamlit cloud server ko HTTP 403 diya. Deno/EJS support install ho chuka ho sakta hai, lekin YouTube server-side block ko guarantee se bypass nahi kiya ja sakta. Isi video ko 'Upload from phone' option se upload karo. Details: "+detail)
    raise RuntimeError("YouTube download failed. Check the link and try phone upload. "+detail)

def timecode(t):
    ms=int((t-int(t))*1000); h=int(t//3600); m=int(t%3600//60); s=int(t%60)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"

def create_clips(src):
    duration=float(run_cmd(["ffprobe","-v","error","-show_entries","format=duration","-of","default=noprint_wrappers=1:nokey=1",str(src)]).strip())
    if duration<15: raise RuntimeError("Video is too short; use at least 15 seconds.")
    model=WhisperModel(whisper_size,device="cpu",compute_type="int8")
    segments=[{"start":float(x.start),"end":float(x.end),"text":x.text.strip()} for x in model.transcribe(str(src),vad_filter=True,beam_size=3)[0]]
    if not segments: raise RuntimeError("No clear speech detected. Try a video with dialogue.")
    keywords=["why","how","secret","mistake","never","best","worst","truth","crazy","amazing","important","actually","imagine","wait","look","because","money","life"]
    ranked=[]
    step=max(8,clip_seconds//4)
    for start in range(0,max(1,int(duration-clip_seconds)+1),step):
        end=min(duration,start+clip_seconds)
        text=" ".join(x["text"] for x in segments if x["end"]>start and x["start"]<end)
        count=len(text.split())
        if count<12: continue
        hits=sum(1 for word in keywords if re.search(r"\\b"+re.escape(word)+r"\\b",text.lower()))
        score=count/max(1,end-start)*10+hits*.8+min(count,100)*.015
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
            args[args.index(vf)+1]+=",subtitles='"+escaped+"':force_style='FontSize=16,Outline=2,Alignment=2,MarginV=110'"
        args += ["-c:v","libx264","-preset","veryfast","-crf","23","-c:a","aac","-b:a","128k","-movflags","+faststart",str(out)]
        run_cmd(args,timeout=900)
        result.append((out,start,end,transcript))
    return result

if st.button("🚀 Generate clips",type="primary",use_container_width=True):
    try:
        if source=="Upload from phone" and uploaded is None:
            st.error("Choose a video from your phone first.")
        else:
            with st.spinner("NOVA is loading video, transcribing speech and creating clips…"):
                for f in WORK.glob("NOVA_clip_*"): f.unlink(missing_ok=True)
                clips=create_clips(get_source())
                st.session_state["nova_clips"]=[(str(p),a,b,t) for p,a,b,t in clips]
            st.success(f"{len(clips)} clips created successfully.")
    except subprocess.TimeoutExpired:
        st.error("Video processing took too long on free hosting. Try a shorter video.")
    except Exception as e:
        st.error(str(e))

clips=st.session_state.get("nova_clips",[])
if clips:
    st.subheader("2. Your clips")
    for i,(path,start,end,transcript) in enumerate(clips,1):
        left,right=st.columns([1,2])
        with left:
            st.video(path)
            st.download_button(f"⬇️ Download clip {i}",Path(path).read_bytes(),file_name=f"NOVA_clip_{i}.mp4",mime="video/mp4",use_container_width=True)
        with right:
            st.markdown(f"**Clip {i} · {int(start)}s–{int(end)}s**")
            st.write(transcript[:700])

    st.divider()
    st.subheader("3. Connect TikTok, Instagram and X (Twitter)")
    st.markdown("NOVA uses Postiz to connect accounts securely. Connect each social profile inside Postiz, then load them here.")
    st.link_button("Open Postiz to connect accounts", "https://platform.postiz.com/settings",use_container_width=True)
    if st.button("🔄 Load connected accounts",use_container_width=True):
        try:
            if not postiz_key:
                st.error("Add your Postiz API key in the sidebar first.")
            else:
                response=requests.get(postiz_url.rstrip("/")+"/integrations",headers={"Authorization":postiz_key},timeout=30)
                response.raise_for_status()
                data=response.json()
                if isinstance(data,dict): data=data.get("integrations",data.get("data",[]))
                st.session_state["nova_integrations"]=data
                st.success(f"{len(data)} connected account(s) found.")
        except Exception as e:
            st.error("Could not load Postiz accounts: "+str(e))

    integrations=st.session_state.get("nova_integrations",[])
    if integrations:
        def provider(item):
            raw=str(item.get("identifier") or item.get("provider") or item.get("name") or "").lower()
            if "instagram" in raw: return "Instagram"
            if "tiktok" in raw: return "TikTok"
            if raw in ("x","twitter") or "twitter" in raw: return "X (Twitter)"
            return str(item.get("name") or item.get("identifier") or "Other")
        choices={}
        for item in integrations:
            label=f"{provider(item)} — {item.get('name') or item.get('username') or item.get('identifier') or item.get('id')}"
            choices[label]=item
        selected=st.multiselect("Select accounts for publishing",list(choices.keys()))
        st.session_state["nova_selected_accounts"]=[choices[x] for x in selected]
        caption=st.text_area("Caption and hashtags","Best moments 🔥 #viral #reels #shorts")
        gap=st.selectbox("Schedule gap between clips",["2 hours","4 hours","6 hours","12 hours","24 hours"],index=1)
        if st.button("📅 Schedule clips to selected accounts",type="primary",disabled=not selected,use_container_width=True):
            try:
                if not postiz_key: raise RuntimeError("Postiz API key missing.")
                chosen=st.session_state["nova_selected_accounts"]
                base=datetime.now(timezone.utc)+timedelta(minutes=20)
                gap_hours=int(gap.split()[0])
                progress=st.progress(0)
                total=len(clips)*len(chosen); done=0
                for i,(path,start,end,transcript) in enumerate(clips):
                    with open(path,"rb") as file:
                        up=requests.post(postiz_url.rstrip("/")+"/upload",headers={"Authorization":postiz_key},files={"file":(Path(path).name,file,"video/mp4")},timeout=180)
                    up.raise_for_status()
                    media=up.json()
                    if isinstance(media,list): media=media[0]
                    if not media.get("path") or not media.get("id"): raise RuntimeError("Postiz upload did not return media id/path: "+str(media)[:500])
                    for account in chosen:
                        raw=str(account.get("identifier") or account.get("provider") or account.get("name") or "").lower()
                        platform="tiktok" if "tiktok" in raw else "instagram" if "instagram" in raw else "x" if "twitter" in raw or raw=="x" else raw
                        payload={"type":"schedule","date":(base+timedelta(hours=gap_hours*i)).isoformat(),"shortLink":False,"tags":[],"posts":[{"integration":{"id":account["id"]},"value":[{"content":caption+"\n\n"+transcript[:180],"image":[{"id":media["id"],"path":media["path"]}]}],"settings":{"__type":platform}}]}
                        posted=requests.post(postiz_url.rstrip("/")+"/posts",headers={"Authorization":postiz_key,"Content-Type":"application/json"},json=payload,timeout=60)
                        posted.raise_for_status()
                        done+=1; progress.progress(done/total)
                st.success(f"{done} scheduling requests sent. Check the Postiz calendar and each platform's publishing status.")
            except Exception as e:
                st.error("Scheduling stopped: "+str(e))
    else:
        st.info("No accounts loaded yet. Connect TikTok, Instagram and X in Postiz, then tap Load connected accounts.")

st.divider()
st.caption("Important: viral selection is an estimate, not a guarantee. Some YouTube links return HTTP 403 from cloud hosting even after runtime setup; upload the video from your phone in that case. Platform posting permissions and formats depend on your connected account.")
