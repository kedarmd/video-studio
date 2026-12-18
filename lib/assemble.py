#!/usr/bin/env python3
"""Shared FilmCraft timeline assembler, spot-check renderer, and H.264 exporter."""
import argparse
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pipeline

TICKS_PER_SEC = 254_016_000_000


def _run_fc(filmcraft_cli, args):
    res = subprocess.run([filmcraft_cli] + args, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(
            f"filmcraft-cli {' '.join(args[:4])} failed (rc={res.returncode}):\n"
            f"STDOUT: {res.stdout[-1500:]}\nSTDERR: {res.stderr[-1500:]}"
        )
    return res


def _collect_items(node, out):
    if isinstance(node, dict):
        if "item" in node and "name" in node and node.get("type") != "Sequence":
            out[node["name"]] = node["item"]
        for v in node.values():
            _collect_items(v, out)
    elif isinstance(node, list):
        for x in node:
            _collect_items(x, out)


def _resolve_v1_clip(project_dir, ch, mf):
    cid = ch["id"]
    gfx_dir = os.path.join(project_dir, "graphics")
    direct_gfx = os.path.join(gfx_dir, f"{cid}.mp4")
    if os.path.exists(direct_gfx):
        return direct_gfx
    if not pipeline.is_scene_chapter(ch):
        candidates = (
            ("intro.mp4", "ec_intro.mp4") if "intro" in cid.lower() else ("outro.mp4", "ec_outro.mp4")
        )
        for name in candidates:
            p = os.path.join(gfx_dir, name)
            if os.path.exists(p):
                return p
        raise FileNotFoundError(f"Missing graphics clip for chapter '{cid}' in {gfx_dir}")

    proc = os.path.join(project_dir, "scenes", "processed", f"{cid}.mp4")
    if os.path.exists(proc):
        return proc
    if cid in mf and mf[cid].get("file"):
        p = mf[cid]["file"]
        p = p if os.path.isabs(p) else os.path.join(project_dir, p)
        if os.path.exists(p):
            return p
    raw = os.path.join(project_dir, "scenes", f"{cid}.mp4")
    if os.path.exists(raw):
        return raw
    raise FileNotFoundError(f"Missing video clip for scene chapter '{cid}'")


def build_assembly(project_dir, do_export=False, spot_checks=True):
    """Assemble V1/V2/A1 in FilmCraft, apply Cross Dissolve transitions, and optionally export."""
    cfg = pipeline.load_config(project_dir)
    filmcraft_cli = pipeline.resolve_tool(cfg, "filmcraft", "filmcraft-cli")
    out_cfg = cfg.get("output", {})

    sb = json.load(open(os.path.join(project_dir, "storyboard.json")))
    spec = pipeline.get_target_spec(sb)
    width = spec["width"]
    height = spec["height"]
    fps = spec["fps"]
    sr = int(out_cfg.get("sample_rate", 48000))
    fmt = out_cfg.get("format", "h264")

    mf_path = os.path.join(project_dir, "scenes", "manifest.json")
    mf = json.load(open(mf_path)) if os.path.exists(mf_path) else {}

    gfx_dir = os.path.join(project_dir, "graphics")
    audio_dir = os.path.join(project_dir, "audio")
    export_dir = os.path.join(project_dir, "export")
    verify_dir = os.path.join(project_dir, "verify", "export_checks")
    os.makedirs(export_dir, exist_ok=True)
    os.makedirs(verify_dir, exist_ok=True)

    fcproj = os.path.join(export_dir, "project.fcproj")
    if os.path.exists(fcproj):
        os.remove(fcproj)

    _run_fc(
        filmcraft_cli,
        [
            "--save-as",
            fcproj,
            "exec",
            "file.newSequence",
            json.dumps(
                {
                    "name": sb.get("title", "Video Studio Sequence"),
                    "width": width,
                    "height": height,
                    "fps": fps,
                    "sampleRate": sr,
                    "video": 3,
                    "audio": 2,
                }
            ),
        ],
    )

    v1_clips = []
    offsets = {}
    cursor = 0.0
    for ch in sb.get("chapters", []):
        cid = ch["id"]
        clip_path = _resolve_v1_clip(project_dir, ch, mf)
        dur = float(mf[cid]["duration"]) if (cid in mf and mf[cid].get("duration")) else pipeline.get_chapter_duration(ch)
        v1_clips.append((cid, clip_path, cursor, dur))
        offsets[cid] = cursor
        cursor += dur

    media_paths = [p for _, p, _, _ in v1_clips]
    v2_overlays = []
    for ch in sb.get("chapters", []):
        cid = ch["id"]
        if cid not in offsets:
            continue
        base = offsets[cid]
        for idx, c in enumerate(ch.get("callouts", [])):
            if not isinstance(c, dict):
                continue
            p = os.path.join(gfx_dir, f"callout_{cid}_{idx:02d}.png")
            if os.path.exists(p):
                media_paths.append(p)
                v2_overlays.append((p, base + float(c["start"]), float(c["end"]) - float(c["start"])))
        for dg in ch.get("diagrams", []):
            if not isinstance(dg, dict) or "id" not in dg:
                continue
            p = os.path.join(gfx_dir, f"{dg['id']}.png")
            if os.path.exists(p):
                media_paths.append(p)
                v2_overlays.append((p, base + float(dg["start"]), float(dg["end"]) - float(dg["start"])))

    master_wav = os.path.join(audio_dir, "master.wav")
    if not os.path.exists(master_wav):
        raise FileNotFoundError(f"Missing audio/master.wav: {master_wav}")
    media_paths.append(master_wav)

    _run_fc(filmcraft_cli, ["--project", fcproj, "--save", "import"] + media_paths)

    insp = json.loads(_run_fc(filmcraft_cli, ["--project", fcproj, "inspect", "project"]).stdout)
    path_to_id = {}
    _collect_items(insp, path_to_id)

    def item_id(p):
        bn = os.path.basename(p)
        if bn in path_to_id:
            return path_to_id[bn]
        raise KeyError(f"Imported item id not found for {p}")

    jsonl_cmds = []
    for _, p, start, dur in v1_clips:
        jsonl_cmds.append(
            {
                "id": "timeline.place",
                "params": {
                    "item": item_id(p),
                    "track": "V1",
                    "seconds": start,
                    "duration": int(round(dur * TICKS_PER_SEC)),
                    "insert": False,
                    "video": True,
                    "audio": False,
                },
            }
        )
    for p, start, dur in v2_overlays:
        jsonl_cmds.append(
            {
                "id": "timeline.place",
                "params": {
                    "item": item_id(p),
                    "track": "V2",
                    "seconds": start,
                    "duration": int(round(dur * TICKS_PER_SEC)),
                    "insert": False,
                    "video": True,
                    "audio": False,
                },
            }
        )
    jsonl_cmds.append(
        {
            "id": "timeline.place",
            "params": {
                "item": item_id(master_wav),
                "track": "A1",
                "seconds": 0.0,
                "insert": False,
                "video": False,
                "audio": True,
            },
        }
    )

    script_place = os.path.join(export_dir, "fc_place.jsonl")
    with open(script_place, "w") as f:
        for c in jsonl_cmds:
            f.write(json.dumps(c) + "\n")
    _run_fc(filmcraft_cli, ["--project", fcproj, "--save", "run", script_place])

    seq = json.loads(_run_fc(filmcraft_cli, ["--project", fcproj, "inspect", "sequence"]).stdout)
    tracks = seq.get("video") or seq.get("sequence", seq).get("video") or seq.get("videoTracks") or []
    trans_cmds = []
    for ti, tr in enumerate(tracks):
        raw_clips = tr.get("items") or tr.get("clips") or []
        clips = sorted(raw_clips, key=lambda c: c.get("start", c.get("timelineStart", 0)))
        if ti == 0:
            for c in clips[1:]:
                trans_cmds.append(
                    {
                        "id": "sequence.applyVideoTransition",
                        "params": {"clip": c.get("clip", c.get("id")), "effect": "Cross Dissolve", "frames": 24, "edge": "in"},
                    }
                )
        elif ti == 1:
            for c in clips:
                cid_val = c.get("clip", c.get("id"))
                trans_cmds.append(
                    {
                        "id": "sequence.applyVideoTransition",
                        "params": {"clip": cid_val, "effect": "Cross Dissolve", "frames": 15, "edge": "in"},
                    }
                )
                trans_cmds.append(
                    {
                        "id": "sequence.applyVideoTransition",
                        "params": {"clip": cid_val, "effect": "Cross Dissolve", "frames": 15, "edge": "out"},
                    }
                )

    if trans_cmds:
        script_trans = os.path.join(export_dir, "fc_transitions.jsonl")
        with open(script_trans, "w") as f:
            for c in trans_cmds:
                f.write(json.dumps(c) + "\n")
        _run_fc(filmcraft_cli, ["--project", fcproj, "--save", "run", script_trans])

    if spot_checks:
        for cid, _, start, dur in v1_clips:
            mid = round(start + dur * 0.5, 2)
            out_png = os.path.join(verify_dir, f"{cid}_{mid:05.1f}s.png")
            _run_fc(filmcraft_cli, ["--project", fcproj, "render", "--seconds", str(mid), "--scale", "0.5", "--out", out_png])

    final_mp4 = os.path.join(export_dir, "final.mp4")
    if do_export:
        _run_fc(filmcraft_cli, ["--project", fcproj, "export", final_mp4, "--format", fmt])

    return fcproj, final_mp4 if do_export else None


def main():
    parser = argparse.ArgumentParser(description="Assemble FilmCraft timeline and optionally export final.mp4.")
    parser.add_argument("--project", required=True, help="Project directory")
    parser.add_argument("--export", action="store_true", help="Also run final MP4 export")
    parser.add_argument("--no-spot-checks", action="store_true", help="Skip rendering spot-check frames")
    args = parser.parse_args()
    fcproj, final_mp4 = build_assembly(
        os.path.abspath(os.path.expanduser(args.project)),
        do_export=args.export,
        spot_checks=not args.no_spot_checks,
    )
    print(f"Assembled {fcproj}" + (f" and exported {final_mp4}" if final_mp4 else ""))


if __name__ == "__main__":
    main()
