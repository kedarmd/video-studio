#!/usr/bin/env python3
"""Shared SoundCraft multi-track SFX & master.wav builder locked to scenes/manifest.json."""
import argparse
import json
import math
import os
import subprocess
import sys
import wave
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pipeline

SR = 48000


def write_wav_stereo_24(path, left, right, sr=SR):
    left = np.clip(left, -0.98, 0.98)
    right = np.clip(right, -0.98, 0.98)
    n = len(left)
    inter = np.empty((n, 2), dtype=np.int32)
    scale = (1 << 23) - 1
    inter[:, 0] = np.round(left * scale).astype(np.int32)
    inter[:, 1] = np.round(right * scale).astype(np.int32)
    raw = inter.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(3)
        wf.setframerate(sr)
        wf.writeframes(raw)


def one_pole_lp(x, cutoff_hz, sr=SR):
    freqs = np.fft.rfftfreq(len(x), d=1.0 / sr)
    h = 1.0 / np.sqrt(1.0 + (freqs / cutoff_hz) ** 4)
    return np.fft.irfft(np.fft.rfft(x) * h, n=len(x))


def bandpass(x, low_hz, high_hz, sr=SR):
    freqs = np.fft.rfftfreq(len(x), d=1.0 / sr)
    hp = 1.0 / np.sqrt(1.0 + (low_hz / np.maximum(freqs, 1.0)) ** 4)
    lp = 1.0 / np.sqrt(1.0 + (freqs / high_hz) ** 4)
    return np.fft.irfft(np.fft.rfft(x) * hp * lp, n=len(x))


def synth_ambient_bed(path, duration, sr=SR):
    rng = np.random.default_rng(42)
    n = int(round(duration * sr))
    chords = [
        [73.42, 110.00, 174.61, 261.63, 329.63],
        [58.27, 87.31, 146.83, 220.00, 293.66],
        [87.31, 130.81, 220.00, 329.63, 392.00],
        [65.41, 98.00, 164.81, 220.00, 293.66],
    ]
    chord_len = 8.0
    left = np.zeros(n, dtype=np.float64)
    right = np.zeros(n, dtype=np.float64)

    for bi in range(int(math.ceil(duration / chord_len))):
        s0 = int(round(bi * chord_len * sr))
        s1 = min(n, int(round((bi + 1) * chord_len * sr + 1.2 * sr)))
        if s0 >= n:
            break
        seg_n = s1 - s0
        ts = np.arange(seg_n, dtype=np.float64) / sr
        env = np.ones(seg_n, dtype=np.float64)
        fi = min(seg_n, int(1.2 * sr))
        fo = min(seg_n, int(1.4 * sr))
        env[:fi] *= np.sin(np.linspace(0, math.pi / 2, fi)) ** 2
        env[-fo:] *= np.cos(np.linspace(0, math.pi / 2, fo)) ** 2

        notes = chords[bi % len(chords)]
        seg_l = np.zeros(seg_n, dtype=np.float64)
        seg_r = np.zeros(seg_n, dtype=np.float64)
        for ni, freq in enumerate(notes):
            det = 0.0022 if ni > 0 else 0.0008
            ph_l = 2.0 * math.pi * freq * (1.0 - det) * ts + rng.uniform(0, 2 * math.pi)
            ph_r = 2.0 * math.pi * freq * (1.0 + det) * ts + rng.uniform(0, 2 * math.pi)
            amp = 0.16 if ni == 0 else (0.10 if ni == 1 else 0.055)
            wl = np.sin(ph_l) + 0.18 * np.sin(2 * ph_l) + 0.05 * np.sin(3 * ph_l)
            wr = np.sin(ph_r) + 0.18 * np.sin(2 * ph_r) + 0.05 * np.sin(3 * ph_r)
            pan = 0.5 + 0.28 * ((ni - 2) / 2.0)
            seg_l += wl * amp * (1.0 - 0.35 * pan)
            seg_r += wr * amp * (0.65 + 0.35 * pan)

        lfo = 0.86 + 0.14 * np.sin(2.0 * math.pi * 0.125 * ts + bi * 0.7)
        left[s0:s1] += seg_l * env * lfo
        right[s0:s1] += seg_r * env * lfo

    beat_sec = 60.0 / 96.0
    arp_idx = 0
    bt = 0.5
    while bt < max(0.0, duration - 4.0):
        bi = int(bt // chord_len)
        notes = chords[bi % len(chords)]
        freq = notes[2 + (arp_idx % 3)] * (2.0 if arp_idx % 8 == 6 else 1.0)
        s0 = int(round(bt * sr))
        s1 = min(n, s0 + int(0.32 * sr))
        if s1 > s0:
            tp = np.arange(s1 - s0, dtype=np.float64) / sr
            penv = np.exp(-tp / 0.075) * (1.0 - np.exp(-tp / 0.008))
            tone = (np.sin(2 * math.pi * freq * tp) + 0.12 * np.sin(4 * math.pi * freq * tp)) * penv * 0.032
            p = 0.38 if arp_idx % 2 == 0 else 0.62
            left[s0:s1] += tone * (1.0 - p)
            right[s0:s1] += tone * p
        arp_idx += 1
        bt += beat_sec * 0.5

    left = one_pole_lp(left, 2400.0, sr)
    right = one_pole_lp(right, 2400.0, sr)

    fi = min(n, int(2.2 * sr))
    fo = min(n, int(3.5 * sr))
    if fi > 0:
        left[:fi] *= np.linspace(0.0, 1.0, fi) ** 1.5
        right[:fi] *= np.linspace(0.0, 1.0, fi) ** 1.5
    if fo > 0:
        left[-fo:] *= np.linspace(1.0, 0.0, fo) ** 1.8
        right[-fo:] *= np.linspace(1.0, 0.0, fo) ** 1.8

    peak = max(np.max(np.abs(left)), np.max(np.abs(right)), 1e-9)
    gain = 0.22 / peak
    write_wav_stereo_24(path, left * gain, right * gain, sr)


def synth_click(path, sr=SR):
    n = int(0.045 * sr)
    t = np.arange(n, dtype=np.float64) / sr
    rng = np.random.default_rng(101)
    body = np.sin(2 * math.pi * (1650.0 * np.exp(-t / 0.006) + 420.0) * t) * np.exp(-t / 0.0055)
    tick = bandpass(rng.standard_normal(n), 1800.0, 5200.0, sr) * np.exp(-t / 0.0032) * 0.55
    sig = (body * 0.65 + tick * 0.45) * (1.0 - np.exp(-t / 0.0005))
    sig = sig / max(np.max(np.abs(sig)), 1e-9) * 0.62
    write_wav_stereo_24(path, sig, sig * 0.96, sr)


def synth_key_tap(path, sr=SR):
    n = int(0.035 * sr)
    t = np.arange(n, dtype=np.float64) / sr
    rng = np.random.default_rng(102)
    thock = np.sin(2 * math.pi * (620.0 * np.exp(-t / 0.004) + 210.0) * t) * np.exp(-t / 0.0048)
    click = bandpass(rng.standard_normal(n), 2200.0, 6200.0, sr) * np.exp(-t / 0.0022) * 0.65
    sig = (thock * 0.65 + click * 0.45) * (1.0 - np.exp(-t / 0.0004))
    sig = sig / max(np.max(np.abs(sig)), 1e-9) * 0.46
    write_wav_stereo_24(path, sig * 0.94, sig, sr)


def synth_scroll_tick(path, sr=SR):
    n = int(0.025 * sr)
    t = np.arange(n, dtype=np.float64) / sr
    sig = np.sin(2 * math.pi * 1180.0 * t) * np.exp(-t / 0.0028) * (1.0 - np.exp(-t / 0.0004))
    sig = sig / max(np.max(np.abs(sig)), 1e-9) * 0.30
    write_wav_stereo_24(path, sig, sig, sr)


def synth_shortcut_pop(path, sr=SR):
    n = int(0.18 * sr)
    t = np.arange(n, dtype=np.float64) / sr
    n1 = np.sin(2 * math.pi * 587.33 * t) * np.exp(-t / 0.032) * (1.0 - np.exp(-t / 0.002))
    t2 = np.maximum(0.0, t - 0.042)
    m2 = (t >= 0.042).astype(np.float64)
    n2 = np.sin(2 * math.pi * 880.00 * t2) * np.exp(-t2 / 0.055) * (1.0 - np.exp(-t2 / 0.002)) * m2
    sig = n1 * 0.5 + n2 * 0.6
    sig = sig / max(np.max(np.abs(sig)), 1e-9) * 0.50
    write_wav_stereo_24(path, sig * 0.96, sig, sr)


def synth_whoosh(path, dur=0.55, peak_amp=0.45, low=220.0, high=1900.0, sr=SR):
    rng = np.random.default_rng(203)
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    env = np.sin(math.pi * (t / dur)) ** 2.2
    noise_l = bandpass(rng.standard_normal(n), low, high, sr)
    noise_r = bandpass(rng.standard_normal(n), low, high, sr)
    sub = np.sin(2 * math.pi * (95.0 + 45.0 * np.sin(math.pi * t / dur)) * t) * 0.35
    l = (noise_l * 0.7 + sub) * env
    r = (noise_r * 0.7 + sub) * env
    pk = max(np.max(np.abs(l)), np.max(np.abs(r)), 1e-9)
    write_wav_stereo_24(path, l / pk * peak_amp, r / pk * peak_amp, sr)


def synth_chime(path, freqs, dur=1.4, stagger=0.055, amp=0.42, sr=SR):
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    l = np.zeros(n, dtype=np.float64)
    r = np.zeros(n, dtype=np.float64)
    for i, f in enumerate(freqs):
        t0 = i * stagger
        ts = np.maximum(0.0, t - t0)
        m = (t >= t0).astype(np.float64)
        env = np.exp(-ts / (dur * 0.32)) * (1.0 - np.exp(-ts / 0.006)) * m
        tone = (np.sin(2 * math.pi * f * ts) + 0.22 * np.sin(4 * math.pi * f * ts)) * env
        pan = 0.35 + 0.30 * (i / max(len(freqs) - 1, 1))
        l += tone * (1.0 - pan)
        r += tone * pan
    pk = max(np.max(np.abs(l)), np.max(np.abs(r)), 1e-9)
    write_wav_stereo_24(path, l / pk * amp, r / pk * amp, sr)


def compute_timeline(sb, mf):
    """Compute [(chapter_id, start_sec, dur_sec), ...] and total duration."""
    timeline = []
    cursor = 0.0
    for ch in sb.get("chapters", []):
        cid = ch["id"]
        if cid in mf and mf[cid].get("duration"):
            dur = float(mf[cid]["duration"])
        else:
            dur = pipeline.get_chapter_duration(ch)
        timeline.append((cid, cursor, dur))
        cursor += dur
    return timeline, cursor


def build_audio_mix(project_dir):
    """Synthesize stems/SFX, build multi-track SoundCraft session, and bounce master.wav."""
    cfg = pipeline.load_config(project_dir)
    sr = int(cfg.get("output", {}).get("sample_rate", SR))
    soundcraft_cli = pipeline.resolve_tool(cfg, "soundcraft", "soundcraft-cli")

    sb = json.load(open(os.path.join(project_dir, "storyboard.json")))
    mf_path = os.path.join(project_dir, "scenes", "manifest.json")
    mf = json.load(open(mf_path)) if os.path.exists(mf_path) else {}

    timeline, total_dur = compute_timeline(sb, mf)
    offsets = {cid: start for cid, start, _ in timeline}

    audio_dir = os.path.join(project_dir, "audio")
    sfx_dir = os.path.join(audio_dir, "sfx")
    os.makedirs(sfx_dir, exist_ok=True)

    bed_wav = os.path.join(sfx_dir, "ambient_bed.wav")
    click_wav = os.path.join(sfx_dir, "click.wav")
    key_wav = os.path.join(sfx_dir, "key_tap.wav")
    scroll_wav = os.path.join(sfx_dir, "scroll_tick.wav")
    pop_wav = os.path.join(sfx_dir, "shortcut_pop.wav")
    whoosh_wav = os.path.join(sfx_dir, "whoosh.wav")
    zoom_wav = os.path.join(sfx_dir, "zoom_whoosh.wav")
    chime_intro = os.path.join(sfx_dir, "chime_intro.wav")
    chime_callout = os.path.join(sfx_dir, "chime_callout.wav")
    chime_diagram = os.path.join(sfx_dir, "chime_diagram.wav")
    chime_outro = os.path.join(sfx_dir, "chime_outro.wav")

    synth_ambient_bed(bed_wav, total_dur, sr)
    synth_click(click_wav, sr)
    synth_key_tap(key_wav, sr)
    synth_scroll_tick(scroll_wav, sr)
    synth_shortcut_pop(pop_wav, sr)
    synth_whoosh(whoosh_wav, dur=0.55, peak_amp=0.42, low=200.0, high=1800.0, sr=sr)
    synth_whoosh(zoom_wav, dur=0.40, peak_amp=0.22, low=320.0, high=1400.0, sr=sr)
    synth_chime(chime_intro, [293.66, 440.00, 523.25, 659.25], dur=2.2, stagger=0.075, amp=0.42, sr=sr)
    synth_chime(chime_callout, [587.33, 880.00], dur=0.75, stagger=0.045, amp=0.22, sr=sr)
    synth_chime(chime_diagram, [440.00, 587.33, 880.00, 1046.50], dur=1.8, stagger=0.06, amp=0.38, sr=sr)
    synth_chime(chime_outro, [349.23, 440.00, 523.25, 659.25, 880.00], dur=2.6, stagger=0.085, amp=0.44, sr=sr)

    cmds = []

    def add(cid, params):
        cmds.append(f"{cid} {json.dumps(params)}")

    add("session.new", {"name": sb.get("title", "Video Studio Session"), "sample_rate": sr, "bit_depth": 24})
    add("track.new", {"kind": "audio", "format": "stereo", "name": "Ambient Bed"})
    add("track.new", {"kind": "audio", "format": "stereo", "name": "Transitions"})
    add("track.new", {"kind": "audio", "format": "stereo", "name": "UI Clicks"})
    add("track.new", {"kind": "audio", "format": "stereo", "name": "Chimes"})
    add("track.new", {"kind": "master", "format": "stereo", "name": "Master"})

    add("mix.volume", {"tracks": ["Ambient Bed"], "db": 1.0})
    add("mix.volume", {"tracks": ["Transitions"], "db": -1.5})
    add("mix.volume", {"tracks": ["UI Clicks"], "db": 1.0})
    add("mix.volume", {"tracks": ["Chimes"], "db": -3.0})
    add("mix.insert", {"track": "Ambient Bed", "slot": 0, "plugin": "eq_7band"})
    add("mix.insert", {"track": "Chimes", "slot": 0, "plugin": "room_reverb"})
    add("mix.insert", {"track": 5, "slot": 0, "plugin": "compressor"})

    def imp(path, track, sec):
        if sec < 0 or sec > total_dur - 0.05:
            return
        add("file.import_audio", {"path": path, "track": track, "at": int(round(sec * sr)), "new_tracks": False})

    imp(bed_wav, "Ambient Bed", 0.0)

    for _, start, _ in timeline[1:]:
        imp(whoosh_wav, "Transitions", max(0.0, start - 0.25))

    for ch in sb.get("chapters", []):
        cid = ch["id"]
        if cid not in offsets:
            continue
        base = offsets[cid]
        for z in ch.get("zooms", []):
            imp(zoom_wav, "Transitions", base + float(z["start"]) - 0.15)

    for cid, info in mf.items():
        if cid not in offsets:
            continue
        base = offsets[cid]
        for ev in info.get("events", []):
            t_glob = base + float(ev["t"])
            kind = ev.get("kind", "")
            if kind == "click":
                imp(click_wav, "UI Clicks", t_glob)
            elif kind == "shortcut":
                imp(pop_wav, "UI Clicks", t_glob)
            elif kind == "key":
                taps = max(1, int(ev.get("count", len(ev.get("text", "")) or 1)))
                for k in range(taps):
                    imp(key_wav, "UI Clicks", t_glob + k * 0.08)
            elif kind == "scroll":
                for k in range(6):
                    imp(scroll_wav, "UI Clicks", t_glob + k * 0.14)

    imp(chime_intro, "Chimes", 0.30)
    for ch in sb.get("chapters", []):
        cid = ch["id"]
        if cid not in offsets:
            continue
        base = offsets[cid]
        for c in ch.get("callouts", []):
            if isinstance(c, dict) and "start" in c:
                imp(chime_callout, "Chimes", base + float(c["start"]))
        for dg in ch.get("diagrams", []):
            if isinstance(dg, dict) and "start" in dg:
                imp(chime_diagram, "Chimes", base + float(dg["start"]))
    if timeline:
        imp(chime_outro, "Chimes", timeline[-1][1] + 0.25)

    script_path = os.path.join(audio_dir, "session.scscript")
    scraft_path = os.path.join(audio_dir, "session.scraft")
    master_wav = os.path.join(audio_dir, "master.wav")
    with open(script_path, "w") as f:
        f.write("\n".join(cmds) + "\n")

    res = subprocess.run(
        [
            soundcraft_cli,
            "script",
            script_path,
            "--save",
            scraft_path,
            "--bounce",
            master_wav,
            "--start",
            "0",
            "--end",
            str(total_dur),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"soundcraft-cli failed (rc={res.returncode}):\n{res.stderr[-1500:]}")
    return scraft_path, master_wav


def main():
    parser = argparse.ArgumentParser(description="Build SoundCraft session & master.wav.")
    parser.add_argument("--project", required=True, help="Project directory")
    args = parser.parse_args()
    scraft, master = build_audio_mix(os.path.abspath(os.path.expanduser(args.project)))
    print(f"Built {scraft} and {master}")


if __name__ == "__main__":
    main()
