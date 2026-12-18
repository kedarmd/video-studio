# video-studio

Agent-agnostic video production toolkit and local Web UI powered by **OBS**, **EffectCraft**, **SoundCraft**, **FilmCraft**, and **FFmpeg**. Designed so any coding agent (Antigravity, Codex, Claude Code, Cursor) produces consistent, verified 1080p60 videos with deterministic stage gates and strict per-project isolation.

## Prerequisites

- **System tools**: `python3` (3.10+), `ffmpeg`, `ffprobe`
- **Python packages**: `pycairo`, `numpy` (`pip install pycairo numpy`)
- **Creative CLIs** (on `PATH` or `~/.local/bin/`, configurable in `studio.config.json`):
  - `effectcraft-cli` — keyframed intros, outros, and motion graphics
  - `soundcraft-cli` — multi-track audio session & `master.wav` bounce
  - `filmcraft-cli` — timeline assembly (`project.fcproj`) and H.264 export
- **Live screen capture (`product-demo` / `tech-explainer-pip`)**:
  - `obs-studio` with OBS WebSocket v5 enabled (`127.0.0.1:4455`)
  - Hyprland (`hyprctl`) + `/dev/uinput` write access for `lib/uinput_mouse.py` (optional `wtype` for keyboard input)

## Local Setup

1. **Clone this repository**:
   ```bash
   git clone https://github.com/kedarmd/video-studio.git ~/dev/video-studio
   cd ~/dev/video-studio
   ```

2. **Install Python dependencies**:
   ```bash
   pip install pycairo numpy
   ```

3. **Install the `video-studio` skill** from [`kedarmd/skills`](https://github.com/kedarmd/skills):
   ```bash
   curl -fsSL https://raw.githubusercontent.com/kedarmd/skills/main/install.sh | bash
   ```
   Or from a local `skills` checkout:
   ```bash
   bash ~/dev/skills/install.sh --local --dir ~/.agents/skills
   # For Codex:
   bash ~/dev/skills/install.sh --local --dir ~/.codex/skills
   ```

4. **Review `studio.config.json`** (optional):
   Adjust output resolution/fps, tool paths (`~/.local/bin/*` by default), OBS WebSocket port/password env (`OBS_WS_PASSWORD`), or toggleable review checkpoints (`"all"`, `"none"`, or `"custom"`).

## Usage

### Option 1: Web UI (Recommended)

Start the local dashboard:
```bash
./video-studio-ui
```
Open `http://127.0.0.1:8765` in your browser to create projects, pick an agent (`agy` / `codex` / etc.), review stage checkpoints, inspect generated frames/audio/storyboard, and stream the exported MP4.

### Web UI Screenshots

**1. Create & Launch a Project**

![Web UI New Video Project](docs/ui-new-project.png)

**2. Project Workspace Tabs**

| Overview & Review | Storyboard |
|---|---|
| ![Web UI Overview & Review](docs/ui-overview.png) | ![Web UI Storyboard](docs/ui-storyboard.png) |

| Media & Outputs | Agent Log |
|---|---|
| ![Web UI Media & Outputs](docs/ui-media.png) | ![Web UI Agent Log](docs/ui-agent-log.png) |

### Option 2: Agent or CLI Pipeline

All projects are strictly isolated under `~/Videos/studio-projects/<slug>/` (`scenes/`, `graphics/`, `audio/`, `verify/`, `export/`):

```bash
# 1. Initialize project
python3 lib/pipeline.py init ~/Videos/studio-projects/my-demo product-demo "My Product Demo"

# 2. Validate storyboard.json against canonical schema
python3 lib/pipeline.py validate-storyboard ~/Videos/studio-projects/my-demo

# 3. Verify capture frames & run stage gates
python3 lib/verify.py --stage capture --project ~/Videos/studio-projects/my-demo

# 4. Generate pycairo callouts & diagrams, then verify graphics
python3 lib/overlays.py --project ~/Videos/studio-projects/my-demo
python3 lib/verify.py --stage graphics --project ~/Videos/studio-projects/my-demo

# 5. Build multi-track SoundCraft mix & bounce master.wav, then verify audio
python3 lib/audio_mix.py --project ~/Videos/studio-projects/my-demo
python3 lib/verify.py --stage audio --project ~/Videos/studio-projects/my-demo

# 6. Assemble FilmCraft timeline, export final.mp4, and verify output
python3 lib/assemble.py --project ~/Videos/studio-projects/my-demo --export
python3 lib/verify.py --stage assemble --project ~/Videos/studio-projects/my-demo
```

## Repository Structure

- `video-studio-ui`: Portable launcher for the Web UI (`127.0.0.1:8765`).
- `studio.config.json`: Global output defaults, tool paths, OBS settings, and `review` checkpoints.
- `templates/`: Presets (`brand.json`, `tech-explainer.json`, `product-demo.json`, `talking-head.json`, `tech-explainer-pip.json`).
- `lib/`:
  - `pipeline.py`: Project isolation, `state.json` management, tool resolution, and canonical `storyboard.json` validation.
  - `verify.py`: Post-event frame extraction and deterministic stage-exit quality gates (`capture`, `graphics`, `audio`, `assemble`).
  - `overlays.py`: Shared `pycairo` callout card & concept diagram overlay builder.
  - `audio_mix.py`: Shared SoundCraft 5-track SFX/ambient builder locked to `scenes/manifest.json`.
  - `assemble.py`: Shared FilmCraft timeline assembler, spot-check renderer, and H.264 exporter.
  - `obs_ws.py`: OBS WebSocket v5 client.
  - `uinput_mouse.py`: Closed-loop `/dev/uinput` pointer & wheel helper for Hyprland/Wayland.
- `ui/`: Local HTTP/1.1 Range-streaming server (`server.py`) and dashboard (`index.html`).
