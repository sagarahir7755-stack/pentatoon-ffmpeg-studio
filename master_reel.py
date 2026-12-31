#!/usr/bin/env python3
"""PentaToon FFmpeg mastering: JSON-driven, no paid APIs."""
import argparse
import json
import logging
import math
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("PentaToon")
BGM = set("desi_swag_boss sneaky_pizzicato cartoon_comedy_1 cartoon_comedy_2 cartoon_chase_1 cartoon_orchestra".split())
SFX = set("cash_register cricket_chirp dramatic_sting fail_trombone gulp pop quack_fail record_scratch tiptoe_pizzicato vine_boom comic_stinger whoosh boing bonk dizzy_trill slap_pop slip spin_whistle whistle_down whistle_up".split())

def num(v, label, low=0, high=None):
    if isinstance(v, bool) or not isinstance(v, (int,float)) or not math.isfinite(v):
        raise ValueError(label + ": nonfinite/non-number")
    v=float(v)
    if v < low or (high is not None and v > high):
        raise ValueError(f"{label}: out of range ({v})")
    return v

def f(v):
    return ("%.6f" % v).rstrip("0").rstrip(".") or "0"

def asset(path, category):
    if not isinstance(path, str) or not path:
        raise ValueError("Missing asset path")
    rel=Path(path)
    allowed = BGM if category == "bgm" else SFX
    if rel.is_absolute() or len(rel.parts)!=3-(category=="bgm") or "/".join(rel.parts[:-1])!=category or rel.suffix!=".mp3" or rel.stem not in allowed:
        raise ValueError("Unverified asset: "+path)
    full=ROOT/rel
    if not full.is_file() or full.stat().st_size==0:
        raise FileNotFoundError("Required asset missing: "+str(full))
    return full

def probe(path):
    raw=subprocess.check_output(["ffprobe","-v","error","-show_entries","format=duration:stream=codec_type","-of","json",str(path)],text=True)
    return json.loads(raw)

def zoom_filter(effects, length, idx, framing=None):
    zooms=[x for x in effects if x.get("type") in ("crash_zoom","punch_in")]
    shakes=[x for x in effects if x.get("type")=="impact_shake"]
    if len(zooms)>1 or len(shakes)>1 or len(zooms)+len(shakes)!=len(effects):
        raise ValueError(f"Scene {idx}: unsupported/duplicate camera FX")
    if not effects: return []
    if zooms:
        z=zooms[0]
        shot = framing if framing is not None else z.get("framing")
        if shot not in (None,"solo","multi"):
            raise ValueError("Camera framing must be solo or multi")
        cap=1.20 if shot=="solo" else 1.10
        req=num(z.get("zoom",1),"zoom",1,1.20)
        effective=min(req,cap)
        if req>cap: LOG.warning("Scene %d: %.2fx zoom safely capped to %.2fx (multi/unspecified framing)",idx,req,cap)
        at=num(z["at_s"],"zoom at_s",0,length)
        ramp=num(z.get("duration_s",0.20),"zoom duration",.001)
        hold=num(z.get("hold_s",1),"zoom hold",0)
        rise=f"min(1,max(0,(n/30-{f(at)})/{f(ramp)}))"
        fall=f"min(1,max(0,(n/30-{f(at+ramp+hold)})/{f(ramp)}))"
        s=lambda x:f"({x}*{x}*(3-2*{x}))"
        zoom=f"(1+{f(effective-1)}*({s(rise)}-{s(fall)}))"
    else: zoom="1"
    chain=[f"scale=w='trunc(1080*({zoom})/2)*2':h='trunc(1920*({zoom})/2)*2':eval=frame:flags=lanczos+accurate_rnd+full_chroma_int"]
    sx=sy="0"
    if shakes:
        sh=shakes[0]
        at=num(sh["at_s"],"shake at_s",0,length)
        duration=num(sh.get("duration_s",.24),"shake duration",.001,.5)
        strength=num(sh.get("strength_px",7),"shake strength",0,10)
        age=f"(n/30-{f(at)})"
        enabled=f"between(n/30,{f(at)},{f(at+duration)})"
        sx=f"({f(strength)}*exp(-8*{age}/{f(duration)})*sin(42*{age})*{enabled})"
        sy=f"({f(strength*.65)}*exp(-8*{age}/{f(duration)})*sin(51*{age})*{enabled})"
    chain.append("crop=w=1080:h=1920:"
        +f"x='max(0,min(in_w-out_w,(in_w-out_w)/2+{sx}))':"
        +f"y='max(0,min(in_h-out_h,(in_h-out_h)/2+{sy}))'")
    return chain

def validate(cue, folder):
    scenes=cue.get("scenes")
    if not isinstance(scenes,list) or not scenes: raise ValueError("No scenes")
    logo=ROOT/"assets/logo.png"
    if not logo.is_file() or logo.stat().st_size==0:
        raise FileNotFoundError("Required transparent logo missing: "+str(logo))
    clips=[]; starts=[]; durations=[]; source_durations=[]; total=0
    for i,scene in enumerate(scenes,1):
        name=f"scene_{i:02d}.mp4"
        if scene.get("file")!=name: raise ValueError(f"Scene {i}: expected {name}")
        clip=folder/name
        if not clip.is_file(): raise FileNotFoundError("Missing release scene: "+str(clip))
        info=probe(clip)
        if not {"video","audio"}.issubset({s["codec_type"] for s in info.get("streams",[])}):
            raise ValueError(f"Scene {i}: video and audio required")
        source_len=float(info["format"]["duration"])
        start=num(scene["trim_in"],"trim_in")
        end=num(scene["trim_out"],"trim_out")
        speed=num(scene["speed"],"speed",1,1.07)
        if end<=start or end>source_len+.04: raise ValueError(f"Scene {i}: invalid trim range")
        duration=(end-start)/speed
        num(scene.get("audio_lead_j_cut_s",0),"J cut",0,.22)
        num(scene.get("audio_tail_l_cut_s",0),"L cut",0,.22)
        zoom_filter(scene.get("camera_fx",[]),duration,i,scene.get("framing"))
        for cue_sfx in scene.get("sfx",[]):
            asset(cue_sfx["file"],"assets/sfx")
            num(cue_sfx["at_s"],"SFX at_s",0,duration)
            num(cue_sfx.get("trim_start",0),"SFX trim_start")
            if "duration" in cue_sfx: num(cue_sfx["duration"],"SFX duration",.01)
            num(cue_sfx.get("gain_db",-11),"SFX gain",-60,6)
        starts.append(total); durations.append(duration); source_durations.append(source_len); total+=duration; clips.append(clip)
    if not cue.get("bgm_segments"): raise ValueError("Mandatory BGM segments absent")
    for item in cue["bgm_segments"]:
        asset(item["file"],"bgm")
        a,b=item["start_scene"],item["end_scene"]
        if not isinstance(a,int) or not isinstance(b,int) or not (1<=a<=b<=len(scenes)): raise ValueError("Invalid BGM range")
        num(item.get("start_offset_s",0),"BGM start offset",0,durations[a-1])
        num(item["base_gain_db"],"BGM gain",-60,0)
        num(item.get("finale_swell_db",0),"BGM swell",0,6)
    for drop in cue.get("bgm_freeze_drops",[]):
        scene=drop["scene"]
        if not isinstance(scene,int) or not 1<=scene<=len(scenes): raise ValueError("Invalid freeze scene")
        num(drop["at_s"],"freeze offset",0,durations[scene-1])
        num(drop["duration_s"],"freeze length",.001)
    return logo,clips,starts,durations,source_durations,total

def measure_volume(path, start, end):
    """Read levels from audio only, on the requested source or timeline window."""
    result=subprocess.run(
        ["ffmpeg","-hide_banner","-nostdin","-nostats","-v","info","-i",str(path),
         "-map","0:a:0","-vn","-sn","-dn","-af",
         f"atrim=start={start:.6f}:end={end:.6f},asetpts=PTS-STARTPTS,volumedetect",
         "-f","null","-"],
        check=True,capture_output=True,text=True)
    def level(name):
        match=re.search(rf"{name}:\s*(-?inf|[-+]?\d+(?:\.\d+)?)\s*dB",result.stderr)
        if not match:
            raise RuntimeError(f"Dialogue QC: {name} missing for {path} ({start:.6f}-{end:.6f}s)")
        return float(match.group(1))
    return level("mean_volume"),level("max_volume")

def verify_dialogue(path, clips, scenes, starts, durations):
    """Inspect the actual dialogue bus used by the master, before BGM/SFX mixing."""
    failures=[]
    for i,(clip,scene,start,length) in enumerate(zip(clips,scenes,starts,durations),1):
        end=start+length
        mean,peak=measure_volume(path,start,end)
        LOG.info("Dialogue QC scene %02d [%.3f-%.3fs]: mean_volume=%.1f dB, max_volume=%.1f dB",
                 i,start,end,mean,peak)
        if i==1:
            continue
        # Inspect the interior as well: adjacent J/L-cut shoulders must not
        # hide a missing scene's dialogue. Compare to the same source window.
        edge=min(.22,length/4)
        if peak < -60:
            low,high=start,end
        else:
            low,high=start+edge,end-edge
            _,core_peak=measure_volume(path,low,high)
            if core_peak >= -60:
                continue
        src_low=scene["trim_in"]+(low-start)*scene["speed"]
        src_high=min(scene["trim_out"],scene["trim_in"]+(high-start)*scene["speed"])
        _,source_peak=measure_volume(clip,src_low,src_high)
        if source_peak >= -60:
            failures.append(f"scene {i:02d} ({low:.3f}-{high:.3f}s; source peak {source_peak:.1f} dB)")
        else:
            LOG.warning("Dialogue QC scene %02d: quiet timeline window matches quiet source (%.1f dB)",i,source_peak)
    if failures:
        raise RuntimeError("Dialogue QC failed: silent dialogue despite audible source: "+", ".join(failures))

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--input-dir",required=True,type=Path)
    ap.add_argument("--cue-file",required=True,type=Path)
    ap.add_argument("--output",required=True,type=Path)
    args=ap.parse_args()
    logging.basicConfig(level=logging.INFO,format="%(levelname)s %(message)s")
    cue=json.loads(args.cue_file.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="pentatoon-dialogue-") as work:
        render_master(args,cue,Path(work))

def render_master(args,cue,work):
    logo,clips,starts,durations,source_durations,total=validate(cue,args.input_dir)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    ins=[]; graph=[]; dialogue_graph=[]
    def source(path,loop=False):
        idx=len(ins); ins.append((path,loop)); return idx
    indexes=[source(path) for path in clips]
    logo_index=source(logo)
    videos=[]; voices=[]
    for i,(scene,idx,offset,duration,source_length) in enumerate(zip(cue["scenes"],indexes,starts,durations,source_durations),1):
        a,b,speed=scene["trim_in"],scene["trim_out"],scene["speed"]
        v=f"v{i}"; d=f"d{i}"
        vf=[f"[{idx}:v]trim=start={f(a)}:end={f(b)}","setpts=PTS-STARTPTS",f"setpts=PTS/{f(speed)}",
            "scale=1080:1920:flags=lanczos+accurate_rnd+full_chroma_int","setsar=1","fps=30"]
        vf+=zoom_filter(scene.get("camera_fx",[]),duration,i,scene.get("framing"))
        vf+=["setsar=1","format=yuv420p"]
        graph.append(",".join(vf)+f"[{v}]"); videos.append(f"[{v}]")
        # J/L bridges use actual source audio shoulder, rather than shifting synchronized speech.
        lead=min(scene.get("audio_lead_j_cut_s",0),a/speed,offset)
        tail=min(scene.get("audio_tail_l_cut_s",0),max(0,(source_length-b)/speed))
        astart=max(0,a-lead*speed); aend=min(source_length,b+tail*speed)
        audio_duration=(aend-astart)/speed
        position=max(0,offset-lead)
        # Place dialogue by inserting actual PCM silence. Do not rely on
        # timestamps or adelay surviving the atempo/amix combination.
        tempo=f"atempo={f(speed)}," if abs(speed-1.0)>1e-4 else ""
        raw=f"raw_{d}"
        dialogue_graph.append(f"[{idx}:a]atrim=start={f(astart)}:end={f(aend)},asetpts=PTS-STARTPTS,{tempo}"
            "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"afade=t=in:st=0:d={f(min(.025,audio_duration/2))},"
            f"afade=t=out:st={f(max(0,audio_duration-.025))}:d={f(min(.025,audio_duration/2))},"
            f"asetpts=N/SR/TB[{raw}]")
        padded=raw
        if position>.001:
            pad=f"pad_{i}"
            padded=f"{d}_padded"
            dialogue_graph.append(f"anullsrc=r=48000:cl=stereo:d={position:.6f},"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,asetpts=PTS-STARTPTS[{pad}]")
            dialogue_graph.append(f"[{pad}][{raw}]concat=n=2:v=0:a=1,asetpts=PTS-STARTPTS[{padded}]")
        dialogue_graph.append(f"[{padded}]asetpts=N/SR/TB,apad=whole_dur={total:.6f},atrim=duration={total:.6f},"
            f"asetpts=N/SR/TB[{d}]")
        voices.append(f"[{d}]")
    graph.append("".join(videos)+f"concat=n={len(videos)}:v=1:a=0[video]")
    graph.append(f"[{logo_index}:v]format=rgba,scale=130:-1:flags=lanczos[logo]")
    graph.append("[video][logo]overlay=x=W-w-18:y=H-h-18:format=auto:eof_action=repeat,format=yuv420p[vout]")
    dialogue_graph.append("".join(voices)+f"amix=inputs={len(voices)}:duration=longest:normalize=0:dropout_transition=0,"
        f"atrim=duration={f(total)},highpass=f=85,equalizer=f=3000:t=q:w=1.2:g=2.5,"
        "acompressor=threshold=-18dB:ratio=3:attack=8:release=120,"
        "loudnorm=I=-16:TP=-1.5:LRA=9:linear=false,aresample=48000,asetpts=N/SR/TB,"
        f"apad=whole_dur={total:.6f},atrim=duration={total:.6f},asetpts=N/SR/TB[dialogue]")
    # Render and check the actual isolated dialogue PCM before the video pass.
    # The final mix reads this same float WAV, so QC cannot see other buses,
    # and video encoding cannot prematurely end the QC output.
    dialogue_wav=work/"dialogue.wav"
    dialogue_cmd=["ffmpeg","-hide_banner","-y"]
    for clip in clips:
        dialogue_cmd+=["-i",str(clip)]
    dialogue_cmd+=["-filter_complex",";".join(dialogue_graph),"-map","[dialogue]",
        "-c:a","pcm_f32le","-ar","48000","-ac","2",str(dialogue_wav)]
    subprocess.run(dialogue_cmd,check=True)
    verify_dialogue(dialogue_wav,clips,cue["scenes"],starts,durations)
    dialogue_idx=source(dialogue_wav)
    effects=[]
    for i,(scene,start) in enumerate(zip(cue["scenes"],starts),1):
        for j,e in enumerate(scene.get("sfx",[]),1):
            idx=source(asset(e["file"],"assets/sfx"))
            tag=f"sfx{i}_{j}"; pos=start+e["at_s"]
            filters=[f"[{idx}:a]"]
            if "duration" in e:
                cut=e["duration"]
                filters.append(f"atrim=start={f(e.get('trim_start',0))}:duration={f(cut)},asetpts=PTS-STARTPTS,")
                filters.append(f"afade=t=out:st={f(max(0,cut-.08))}:d={f(min(.08,cut))},")
            elif e.get("trim_start",0):
                filters.append(f"atrim=start={f(e['trim_start'])},asetpts=PTS-STARTPTS,")
            filters.append("aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,")
            filters.append(f"volume={f(e.get('gain_db',-11))}dB,adelay={round(pos*1000)}:all=1,atrim=duration={f(total)}[{tag}]")
            graph.append("".join(filters)); effects.append(f"[{tag}]")
    if effects: graph.append("".join(effects)+f"amix=inputs={len(effects)}:normalize=0:dropout_transition=0,atrim=duration={f(total)}[sfx]")
    else: graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={f(total)}[sfx]")
    musics=[]
    for j,e in enumerate(cue["bgm_segments"],1):
        idx=source(asset(e["file"],"bgm"),True)
        start=starts[e["start_scene"]-1]+e.get("start_offset_s",0)
        stop=starts[e["end_scene"]-1]+durations[e["end_scene"]-1]
        length=stop-start
        if length<=0: raise ValueError("BGM duration zero")
        tag=f"music{j}"
        filters=[f"[{idx}:a]atrim=duration={f(length)},asetpts=PTS-STARTPTS,",
            f"aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={f(e['base_gain_db'])}dB,"]
        boost=e.get("finale_swell_db",0)
        if boost:
            at=max(0,length-1.2)
            filters.append(f"volume='pow(10,({f(boost)}*min(1,max(0,(t-{f(at)})/1.2)))/20)':eval=frame,")
        filters.extend([f"afade=t=in:st=0:d={f(min(.08,length/3))},",
            f"afade=t=out:st={f(max(0,length-.1))}:d={f(min(.1,length/3))},",
            f"adelay={round(start*1000)}:all=1,atrim=duration={f(total)}[{tag}]"])
        graph.append("".join(filters)); musics.append(f"[{tag}]")
    graph.append("".join(musics)+f"amix=inputs={len(musics)}:normalize=0:dropout_transition=0,atrim=duration={f(total)}[bgm_raw]")
    previous="bgm_raw"
    for j,d in enumerate(cue.get("bgm_freeze_drops",[]),1):
        begin=starts[d["scene"]-1]+d["at_s"]; stop=min(total,begin+d["duration_s"])
        tag=f"freeze{j}"
        graph.append(f"[{previous}]volume=0:enable='between(t,{f(begin)},{f(stop)})'[{tag}]")
        previous=tag
    graph.append(f"[{dialogue_idx}:a]asplit=2[voice_master][detector]")
    graph.append(f"[{previous}][detector]sidechaincompress=threshold=0.035:ratio=10:attack=12:release=300:makeup=1,atrim=duration={f(total)}[bgm]")
    ambient_dir=ROOT/"assets/ambience"
    tracks=sorted(x for x in ambient_dir.iterdir() if x.is_file() and x.suffix.lower() in (".mp3",".wav",".m4a",".flac",".ogg",".aac")) if ambient_dir.is_dir() else []
    if tracks:
        idx=source(tracks[0],True)
        graph.append(f"[{idx}:a]atrim=duration={f(total)},asetpts=PTS-STARTPTS,"
            "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=-34dB[ambience]")
    else:
        LOG.warning("No ambience file; continuing without ambience audio")
        graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={f(total)}[ambience]")
    graph.append("[voice_master][sfx][bgm][ambience]amix=inputs=4:normalize=0:dropout_transition=0,"
        f"atrim=duration={f(total)},loudnorm=I=-14:TP=-1.0:LRA=9,"
        "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[aout]")
    command=["ffmpeg","-hide_banner","-y"]
    for path,loop in ins:
        if loop: command+=["-stream_loop","-1"]
        command+=["-i",str(path)]
    command+=["-filter_complex",";".join(graph),"-map","[vout]","-map","[aout]",
        "-c:v","libx264","-profile:v","high","-crf","16","-preset","slow",
        "-pix_fmt","yuv420p","-r","30","-colorspace","bt709",
        "-color_primaries","bt709","-color_trc","bt709","-movflags","+faststart",
        "-c:a","aac","-ar","48000","-ac","2","-b:a","192k","-t",f(total),str(args.output)]
    LOG.info("Rendering %d scenes, %.3fs; SFX %d",len(clips),total,len(effects))
    subprocess.run(command,check=True)
    if not args.output.is_file() or args.output.stat().st_size==0:
        raise RuntimeError("FFmpeg generated no video")
    LOG.info("Master created: %s",args.output)

if __name__=="__main__":
    try: main()
    except (ValueError,FileNotFoundError,RuntimeError,subprocess.CalledProcessError) as exc:
        logging.error("Mastering failed: %s",exc)
        raise SystemExit(1) from exc
