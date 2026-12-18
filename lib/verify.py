"""Verification frame generator & deterministic stage-exit quality gates."""
import argparse
import glob
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pipeline


def extract_event_frames(video_path, events, out_dir, offset_after=0.6):
    os.makedirs(out_dir, exist_ok=True)
    base = os.path.splitext(os.path.basename(video_path))[0]
    outputs = []
    for idx, ev in enumerate(events):
        ts = round(ev["t"] + offset_after, 3)
        out_png = os.path.join(out_dir, f"{base}_ev{idx:02d}_{ts}s.png")
        subprocess.run(
            ["ffmpeg", "-y", "-ss", str(ts), "-i", video_path, "-frames:v", "1", "-vf", "scale=960:-1", out_png, "-loglevel", "error"],
            check=True,
        )
        outputs.append({"event": ev, "ts": ts, "png": out_png})
    return outputs


def verify_manifest(manifest_path, out_dir):
    mf = json.load(open(manifest_path))
    report = {}
    for name, info in mf.items():
        report[name] = extract_event_frames(info["file"], info.get("events", []), out_dir)
    return report


def ffprobe_media(path):
    """Return (streams, format_dict) from ffprobe."""
    res = subprocess.run(
        ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe failed for {path}: {res.stderr.strip()}")
    data = json.loads(res.stdout)
    return data.get("streams", []), data.get("format", {})


def _parse_fps(rate_str):
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            d = float(den)
            return float(num) / d if d else 0.0
        except ValueError:
            return 0.0
    try:
        return float(rate_str)
    except ValueError:
        return 0.0


def _load_storyboard(project_dir):
    sb_path = os.path.join(project_dir, "storyboard.json")
    if not os.path.exists(sb_path):
        return None, [f"Missing storyboard.json in {project_dir}"]
    try:
        return json.load(open(sb_path)), []
    except Exception as exc:
        return None, [f"Invalid storyboard.json: {exc}"]


def _resolve_project_file(project_dir, path_str):
    if os.path.isabs(path_str):
        return path_str
    return os.path.join(project_dir, path_str)


def verify_capture(project_dir, sb):
    errors = []
    spec = pipeline.get_target_spec(sb)
    exp_w, exp_h, exp_fps = spec["width"], spec["height"], spec["fps"]

    mf_path = os.path.join(project_dir, "scenes", "manifest.json")
    if not os.path.exists(mf_path):
        return [f"Missing scenes/manifest.json in {project_dir}"]
    try:
        mf = json.load(open(mf_path))
    except Exception as exc:
        return [f"Invalid scenes/manifest.json: {exc}"]
    if not isinstance(mf, dict) or not mf:
        return ["scenes/manifest.json is empty"]

    scene_chapters = [ch for ch in sb.get("chapters", []) if pipeline.is_scene_chapter(ch)]
    for ch in scene_chapters:
        cid = ch.get("id")
        if cid not in mf:
            errors.append(f"Scene chapter '{cid}' missing from scenes/manifest.json")

    real_proj = os.path.realpath(project_dir)
    verify_cap_dir = os.path.join(project_dir, "verify", "capture")
    for cid, info in mf.items():
        fpath = _resolve_project_file(project_dir, info.get("file", ""))
        if not fpath or not os.path.exists(fpath):
            errors.append(f"Scene '{cid}': missing video file '{fpath}'")
            continue
        if not os.path.realpath(fpath).startswith(real_proj + os.sep):
            errors.append(f"Scene '{cid}': file '{fpath}' escapes project directory")
            continue
        try:
            streams, fmt = ffprobe_media(fpath)
        except Exception as exc:
            errors.append(f"Scene '{cid}': {exc}")
            continue
        vstreams = [s for s in streams if s.get("codec_type") == "video"]
        if not vstreams:
            errors.append(f"Scene '{cid}': no video stream in {fpath}")
        else:
            vs = vstreams[0]
            w, h = int(vs.get("width", 0)), int(vs.get("height", 0))
            fps = _parse_fps(vs.get("r_frame_rate", ""))
            if (w, h) != (exp_w, exp_h):
                errors.append(f"Scene '{cid}': resolution {w}x{h} != {exp_w}x{exp_h}")
            if abs(fps - exp_fps) > 1.0:
                errors.append(f"Scene '{cid}': fps {fps:.2f} != {exp_fps}")

        events = info.get("events", [])
        if not events:
            errors.append(f"Scene '{cid}': no events logged in scenes/manifest.json")
        else:
            base = os.path.splitext(os.path.basename(fpath))[0]
            frames = glob.glob(os.path.join(verify_cap_dir, f"{base}_ev*.png"))
            if not frames:
                frames = glob.glob(os.path.join(verify_cap_dir, f"{cid}_ev*.png"))
            if not frames:
                errors.append(
                    f"Scene '{cid}': missing post-event verification frames in verify/capture/ ({base}_ev*.png)"
                )

    return errors


def _find_intro_outro(gfx_dir):
    intro = None
    for name in ("intro.mp4", "ec_intro.mp4"):
        p = os.path.join(gfx_dir, name)
        if os.path.exists(p):
            intro = p
            break
    outro = None
    for name in ("outro.mp4", "ec_outro.mp4"):
        p = os.path.join(gfx_dir, name)
        if os.path.exists(p):
            outro = p
            break
    return intro, outro


def verify_graphics(project_dir, sb):
    errors = []
    spec = pipeline.get_target_spec(sb)
    exp_w, exp_h, exp_fps = spec["width"], spec["height"], spec["fps"]
    gfx_dir = os.path.join(project_dir, "graphics")

    intro, outro = _find_intro_outro(gfx_dir)
    for label, path in (("intro", intro), ("outro", outro)):
        if not path:
            errors.append(f"Missing {label} render in graphics/ (expected {label}.mp4 or ec_{label}.mp4)")
            continue
        try:
            streams, _ = ffprobe_media(path)
            vstreams = [s for s in streams if s.get("codec_type") == "video"]
            if not vstreams:
                errors.append(f"{label} render has no video stream: {path}")
            else:
                vs = vstreams[0]
                w, h = int(vs.get("width", 0)), int(vs.get("height", 0))
                fps = _parse_fps(vs.get("r_frame_rate", ""))
                if (w, h) != (exp_w, exp_h):
                    errors.append(f"{label} render resolution {w}x{h} != {exp_w}x{exp_h}")
                if abs(fps - exp_fps) > 1.0:
                    errors.append(f"{label} render fps {fps:.2f} != {exp_fps}")
        except Exception as exc:
            errors.append(f"{label} render probe failed: {exc}")

    tpl = sb.get("template", "product-demo")
    is_no_capture = tpl == "tech-explainer"
    for ch in sb.get("chapters", []):
        cid = ch.get("id", "")
        if is_no_capture and "intro" not in cid.lower() and "outro" not in cid.lower():
            ch_mp4 = None
            for cand in (
                os.path.join(gfx_dir, f"{cid}.mp4"),
                os.path.join(project_dir, "scenes", "processed", f"{cid}.mp4"),
            ):
                if os.path.exists(cand):
                    ch_mp4 = cand
                    break
            if not ch_mp4:
                errors.append(f"Chapter '{cid}': missing 1080p60 render (graphics/{cid}.mp4)")
            else:
                try:
                    streams, _ = ffprobe_media(ch_mp4)
                    vstreams = [s for s in streams if s.get("codec_type") == "video"]
                    if not vstreams:
                        errors.append(f"Chapter '{cid}' render has no video stream: {ch_mp4}")
                    else:
                        vs = vstreams[0]
                        w, h = int(vs.get("width", 0)), int(vs.get("height", 0))
                        fps = _parse_fps(vs.get("r_frame_rate", ""))
                        if (w, h) != (exp_w, exp_h):
                            errors.append(f"Chapter '{cid}' resolution {w}x{h} != {exp_w}x{exp_h}")
                        if abs(fps - exp_fps) > 1.0:
                            errors.append(f"Chapter '{cid}' fps {fps:.2f} != {exp_fps}")
                except Exception as exc:
                    errors.append(f"Chapter '{cid}' probe failed: {exc}")

        if not pipeline.is_scene_chapter(ch):
            continue
        callouts = ch.get("callouts", [])
        if tpl == "product-demo" and not callouts:
            errors.append(f"Chapter '{cid}': missing per-chapter callouts[] in storyboard.json")
            continue
        for idx, c in enumerate(callouts):
            if not isinstance(c, dict):
                errors.append(f"Chapter '{cid}': callout[{idx}] is not a structured object")
                continue
            png_path = os.path.join(gfx_dir, f"callout_{cid}_{idx:02d}.png")
            if not os.path.exists(png_path):
                errors.append(f"Missing pycairo callout overlay: graphics/callout_{cid}_{idx:02d}.png")
        for dg in ch.get("diagrams", []):
            dg_id = dg.get("id") if isinstance(dg, dict) else str(dg)
            dg_path = os.path.join(gfx_dir, f"{dg_id}.png")
            if not os.path.exists(dg_path):
                errors.append(f"Missing diagram overlay: graphics/{dg_id}.png")

    return errors


def verify_audio(project_dir, sb):
    errors = []
    scraft_path = os.path.join(project_dir, "audio", "session.scraft")
    if not os.path.exists(scraft_path):
        return [f"Missing audio/session.scraft in {project_dir}"]
    try:
        sc = json.load(open(scraft_path))
    except Exception as exc:
        return [f"Invalid audio/session.scraft: {exc}"]

    tracks = sc.get("tracks", [])
    by_name = {str(t.get("name", "")).strip().lower(): t for t in tracks}
    required_tracks = ["Ambient Bed", "Transitions", "UI Clicks", "Chimes"]
    for req in required_tracks:
        tr = by_name.get(req.lower())
        if not tr:
            errors.append(f"audio/session.scraft missing required track '{req}'")
            continue
        clip_count = sum(len(pl.get("clips", [])) for pl in tr.get("playlists", []))
        if clip_count == 0:
            errors.append(f"audio/session.scraft track '{req}' has 0 clips")

    master_wav = os.path.join(project_dir, "audio", "master.wav")
    if not os.path.exists(master_wav):
        errors.append("Missing audio/master.wav")
    else:
        try:
            streams, fmt = ffprobe_media(master_wav)
            astreams = [s for s in streams if s.get("codec_type") == "audio"]
            if not astreams:
                errors.append("audio/master.wav has no audio stream")
            dur = float(fmt.get("duration", 0) or 0)
            if dur <= 0:
                errors.append("audio/master.wav has 0s duration")
            else:
                expected_dur = sum(pipeline.get_chapter_duration(c) for c in sb.get("chapters", []))
                mf_path = os.path.join(project_dir, "scenes", "manifest.json")
                if os.path.exists(mf_path):
                    try:
                        mf = json.load(open(mf_path))
                        mf_dur = 0.0
                        for ch in sb.get("chapters", []):
                            cid = ch.get("id")
                            if cid in mf and mf[cid].get("duration"):
                                mf_dur += float(mf[cid]["duration"])
                            else:
                                mf_dur += pipeline.get_chapter_duration(ch)
                        expected_dur = mf_dur
                    except Exception:
                        pass
                if expected_dur > 0 and abs(dur - expected_dur) > 5.0:
                    errors.append(
                        f"audio/master.wav duration ({dur:.1f}s) differs from timeline duration ({expected_dur:.1f}s) by >5s"
                    )
        except Exception as exc:
            errors.append(f"audio/master.wav probe failed: {exc}")

    return errors


def verify_assemble(project_dir, sb, min_bitrate_kbps=8000):
    errors = []
    spec = pipeline.get_target_spec(sb)
    exp_w, exp_h, exp_fps = spec["width"], spec["height"], spec["fps"]

    fcproj_path = os.path.join(project_dir, "export", "project.fcproj")
    if not os.path.exists(fcproj_path):
        errors.append("Missing export/project.fcproj")
    else:
        try:
            fc = json.load(open(fcproj_path))
            items = fc.get("project", {}).get("items", {})
            seqs = [
                it["kind"]["Sequence"]
                for it in items.values()
                if isinstance(it, dict) and isinstance(it.get("kind"), dict) and "Sequence" in it["kind"]
            ]
            if not seqs:
                errors.append("export/project.fcproj has no Sequence")
            else:
                seq = seqs[0]
                vtracks = seq.get("video_tracks", [])
                atracks = seq.get("audio_tracks", [])
                v1_items = len(vtracks[0].get("items", [])) if len(vtracks) > 0 else 0
                v2_items = len(vtracks[1].get("items", [])) if len(vtracks) > 1 else 0
                a1_items = len(atracks[0].get("items", [])) if len(atracks) > 0 else 0
                transitions = sum(len(t.get("transitions", [])) for t in vtracks)
                if v1_items < 2:
                    errors.append(f"project.fcproj V1 has only {v1_items} items (expected >= 2)")
                if v2_items == 0:
                    errors.append("project.fcproj V2 has 0 overlay items (missing callouts/diagrams)")
                if a1_items == 0:
                    errors.append("project.fcproj A1 has 0 audio items")
                if transitions == 0:
                    errors.append("project.fcproj has 0 video transitions")
        except Exception as exc:
            errors.append(f"Invalid export/project.fcproj: {exc}")

    final_mp4 = os.path.join(project_dir, "export", "final.mp4")
    if not os.path.exists(final_mp4):
        errors.append("Missing export/final.mp4")
    else:
        try:
            streams, fmt = ffprobe_media(final_mp4)
            vstreams = [s for s in streams if s.get("codec_type") == "video"]
            astreams = [s for s in streams if s.get("codec_type") == "audio"]
            if not vstreams:
                errors.append("export/final.mp4 has no video stream")
            else:
                vs = vstreams[0]
                w, h = int(vs.get("width", 0)), int(vs.get("height", 0))
                fps = _parse_fps(vs.get("r_frame_rate", ""))
                if (w, h) != (exp_w, exp_h):
                    errors.append(f"export/final.mp4 resolution {w}x{h} != {exp_w}x{exp_h}")
                if abs(fps - exp_fps) > 1.0:
                    errors.append(f"export/final.mp4 fps {fps:.2f} != {exp_fps}")
            if not astreams:
                errors.append("export/final.mp4 has no audio stream")
            elif astreams[0].get("codec_name") != "aac":
                errors.append(f"export/final.mp4 audio codec is '{astreams[0].get('codec_name')}' (expected 'aac')")

            bitrate_bps = int(fmt.get("bit_rate", 0) or 0)
            bitrate_kbps = bitrate_bps / 1000.0
            if bitrate_kbps < min_bitrate_kbps:
                errors.append(
                    f"export/final.mp4 bitrate {bitrate_kbps:.0f} kbps < minimum {min_bitrate_kbps} kbps"
                )
        except Exception as exc:
            errors.append(f"export/final.mp4 probe failed: {exc}")

    return errors


STAGE_CHECKS = {
    "capture": verify_capture,
    "graphics": verify_graphics,
    "audio": verify_audio,
    "assemble": verify_assemble,
}


def main():
    parser = argparse.ArgumentParser(description="Deterministic stage-exit quality gates for video-studio.")
    parser.add_argument("--stage", required=True, choices=["capture", "graphics", "audio", "assemble", "all"])
    parser.add_argument("--project", required=True, help="Path to project directory")
    parser.add_argument("--min-bitrate", type=int, default=8000, help="Minimum export bitrate in kbps (default: 8000)")
    args = parser.parse_args()

    project_dir = os.path.abspath(os.path.expanduser(args.project))
    sb, sb_errs = _load_storyboard(project_dir)
    if sb_errs:
        for e in sb_errs:
            print(f"FAIL: {e}", file=sys.stderr)
        sys.exit(1)

    stages = ["capture", "graphics", "audio", "assemble"] if args.stage == "all" else [args.stage]
    all_errors = {}
    for st in stages:
        if st == "assemble":
            errs = verify_assemble(project_dir, sb, min_bitrate_kbps=args.min_bitrate)
        else:
            errs = STAGE_CHECKS[st](project_dir, sb)
        if errs:
            all_errors[st] = errs
            print(f"[FAIL] stage '{st}' ({len(errs)} issue(s)):")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"[PASS] stage '{st}'")

    if all_errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
