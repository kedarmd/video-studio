# video-studio

Agent-agnostic video production toolkit powered by **OBS**, **EffectCraft**, **SoundCraft**, **FilmCraft**, and **FFmpeg**.

## Structure
- `studio.config.json`: Global output defaults, tool paths, and toggleable `review` checkpoints (`"all"`, `"none"`, or per-stage booleans).
- `templates/`: Reusable presets (`brand.json`, `talking-head.json`, `product-demo.json`, `tech-explainer-pip.json`).
- `lib/`:
  - `obs_ws.py`: OBS WebSocket v5 client.
  - `uinput_mouse.py`: Smooth `/dev/uinput` pointer & wheel helper for Wayland.
  - `pipeline.py`: Project initializer, `state.json` tracker, and checkpoint logic.
  - `verify.py`: Extracts post-click verification frames from `manifest.json` so every UI interaction is visually confirmed before editing.

## Usage
Load the `video-studio` skill (`~/.agents/skills/video-studio/SKILL.md`) in any compatible coding agent (Antigravity, Codex, Claude Code, Cursor) and describe the video you want to make.
