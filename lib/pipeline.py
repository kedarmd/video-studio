"""Project state, isolation, canonical storyboard schema, and review-checkpoint manager."""
import json
import os
import re
import shutil
import sys

STUDIO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECTS_ROOT = os.path.realpath(
    os.path.expanduser(os.environ.get("VIDEO_STUDIO_PROJECTS_DIR", "~/Videos/studio-projects"))
)

CANONICAL_STORYBOARD_SCHEMA = {
    "required": ["title", "template", "target", "chapters"],
    "target_required": ["resolution", "fps", "duration_seconds"],
    "chapter_required": ["id", "title", "duration_seconds", "callouts", "actions"],
    "callout_required": ["start", "end", "badge", "title", "body"],
}


def validate_project_dir(project_dir):
    """Enforce strict project isolation inside ~/Videos/studio-projects/<slug>/."""
    real_dir = os.path.realpath(os.path.abspath(os.path.expanduser(project_dir)))
    parent = os.path.dirname(real_dir)
    slug = os.path.basename(real_dir)
    if parent != PROJECTS_ROOT or not slug or slug in (".", "..") or not re.match(r"^[A-Za-z0-9._-]+$", slug):
        raise ValueError(
            f"Project directory must be a direct slug under {PROJECTS_ROOT} "
            f"(got: {real_dir})"
        )
    return real_dir


def parse_resolution(val):
    """Parse '1920x1080' or [1920, 1080] into (width, height), or return None."""
    if isinstance(val, str) and "x" in val.lower():
        parts = val.lower().split("x", 1)
        try:
            w, h = int(parts[0].strip()), int(parts[1].strip())
            if w > 0 and h > 0:
                return (w, h)
        except ValueError:
            return None
    elif isinstance(val, (list, tuple)) and len(val) == 2:
        try:
            w, h = int(val[0]), int(val[1])
            if w > 0 and h > 0:
                return (w, h)
        except (TypeError, ValueError):
            return None
    return None


def get_target_spec(sb):
    """Extract normalized (width, height, fps, duration_seconds) from canonical or legacy storyboard."""
    target = sb.get("target")
    if isinstance(target, dict):
        res = parse_resolution(target.get("resolution"))
        fps = target.get("fps")
        dur = target.get("duration_seconds")
    else:
        res = parse_resolution(sb.get("target_resolution"))
        fps = sb.get("fps")
        dur = sb.get("estimated_total_seconds")
    w, h = res if res else (1920, 1080)
    return {
        "width": w,
        "height": h,
        "fps": float(fps) if fps else 60.0,
        "duration_seconds": float(dur) if dur else 0.0,
    }


def get_chapter_duration(ch):
    """Return chapter duration in seconds from canonical or legacy field."""
    val = ch.get("duration_seconds", ch.get("duration", ch.get("duration_sec", 0)))
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


def is_scene_chapter(ch):
    """Return True if a chapter represents a recorded scene (not intro/outro)."""
    ctype = ch.get("type", "")
    cid = str(ch.get("id", "")).lower()
    if ctype == "effectcraft":
        return False
    if ctype in ("obs_scene", "camera"):
        return True
    return "intro" not in cid and "outro" not in cid


def validate_storyboard(sb_or_path):
    """Validate storyboard.json against the canonical schema. Returns list of error strings."""
    if isinstance(sb_or_path, (str, os.PathLike)):
        path = str(sb_or_path)
        if os.path.isdir(path):
            path = os.path.join(path, "storyboard.json")
        if not os.path.exists(path):
            return [f"Missing storyboard.json: {path}"]
        try:
            with open(path) as f:
                sb = json.load(f)
        except Exception as exc:
            return [f"Invalid JSON in {path}: {exc}"]
    elif isinstance(sb_or_path, dict):
        sb = sb_or_path
    else:
        return ["Storyboard must be a dict or path to storyboard.json"]

    errors = []
    if not isinstance(sb.get("title"), str) or not sb["title"].strip():
        errors.append("Missing or empty 'title' string")

    tpl = sb.get("template")
    if not isinstance(tpl, str) or not tpl.strip():
        errors.append("Missing or empty 'template' string")
    else:
        tpl_path = os.path.join(STUDIO_ROOT, "templates", f"{tpl}.json")
        if not os.path.exists(tpl_path):
            errors.append(f"Unknown template '{tpl}' (expected {tpl_path})")

    target = sb.get("target")
    if not isinstance(target, dict):
        errors.append("Missing 'target' object with {resolution, fps, duration_seconds}")
    else:
        if not parse_resolution(target.get("resolution")):
            errors.append("target.resolution must be 'WxH' (e.g. '1920x1080') or [W, H]")
        fps = target.get("fps")
        if not isinstance(fps, (int, float)) or fps <= 0:
            errors.append("target.fps must be a positive number")
        dur = target.get("duration_seconds")
        if not isinstance(dur, (int, float)) or dur <= 0:
            errors.append("target.duration_seconds must be a positive number")

    chapters = sb.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        errors.append("Missing or empty 'chapters' array")
        return errors

    seen_ids = set()
    for idx, ch in enumerate(chapters):
        prefix = f"chapters[{idx}]"
        if not isinstance(ch, dict):
            errors.append(f"{prefix}: must be an object")
            continue
        cid = ch.get("id")
        if not isinstance(cid, str) or not cid.strip():
            errors.append(f"{prefix}: missing non-empty 'id'")
        elif cid in seen_ids:
            errors.append(f"{prefix}: duplicate chapter id '{cid}'")
        else:
            seen_ids.add(cid)
            prefix = f"chapters[{idx}] ({cid})"

        if not isinstance(ch.get("title"), str) or not ch["title"].strip():
            errors.append(f"{prefix}: missing non-empty 'title'")

        cdur = ch.get("duration_seconds")
        if not isinstance(cdur, (int, float)) or cdur <= 0:
            errors.append(f"{prefix}: 'duration_seconds' must be a positive number")

        if "callouts" not in ch or not isinstance(ch["callouts"], list):
            errors.append(f"{prefix}: missing 'callouts' array")
        else:
            for c_idx, c in enumerate(ch["callouts"]):
                if not isinstance(c, dict):
                    errors.append(f"{prefix}.callouts[{c_idx}]: must be an object {{start, end, badge, title, body}}")
                    continue
                for req in CANONICAL_STORYBOARD_SCHEMA["callout_required"]:
                    if req not in c or c[req] is None or (isinstance(c[req], str) and not c[req].strip()):
                        errors.append(f"{prefix}.callouts[{c_idx}]: missing '{req}'")
                if isinstance(c.get("start"), (int, float)) and isinstance(c.get("end"), (int, float)):
                    if c["end"] <= c["start"]:
                        errors.append(f"{prefix}.callouts[{c_idx}]: 'end' must be > 'start'")

        if "actions" not in ch or not isinstance(ch["actions"], list):
            errors.append(f"{prefix}: missing 'actions' array")

        if is_scene_chapter(ch):
            if isinstance(ch.get("actions"), list) and len(ch["actions"]) == 0:
                errors.append(f"{prefix}: scene chapter must have at least 1 action in 'actions'")
            if tpl == "product-demo" and isinstance(ch.get("callouts"), list) and len(ch["callouts"]) == 0:
                errors.append(f"{prefix}: product-demo scene chapter must have at least 1 structured callout in 'callouts'")

    return errors


def load_config(project_dir=None):
    cfg = json.load(open(os.path.join(STUDIO_ROOT, "studio.config.json")))
    if project_dir:
        override = os.path.join(project_dir, "studio.config.json")
        if os.path.exists(override):
            cfg.update(json.load(open(override)))
    return cfg


def resolve_tool(cfg, key, default_bin):
    """Resolve a CLI tool path from config (~ expanded) or PATH."""
    raw = cfg.get("tools", {}).get(key, "")
    if raw:
        expanded = os.path.expanduser(raw)
        if os.path.exists(expanded):
            return expanded
    found = shutil.which(default_bin)
    if found:
        return found
    return os.path.expanduser(raw) if raw else default_bin


def load_template(name):
    path = os.path.join(STUDIO_ROOT, "templates", f"{name}.json")
    if not os.path.exists(path):
        raise FileNotFoundError(f"Unknown template: {name} ({path})")
    return json.load(open(path))


def init_project(project_dir, template_name, title):
    project_dir = validate_project_dir(project_dir)
    os.makedirs(project_dir, exist_ok=True)
    for sub in ("inputs", "scenes", "graphics", "audio", "verify", "export"):
        os.makedirs(os.path.join(project_dir, sub), exist_ok=True)
    tpl = load_template(template_name)
    state_path = os.path.join(project_dir, "state.json")
    state = {
        "title": title,
        "template": template_name,
        "stages": {s: "pending" for s in tpl["stages"]},
        "artifacts": {},
    }
    with open(state_path, "w") as f:
        json.dump(state, f, indent=2)
    return state


def should_review(cfg, stage_name):
    rev = cfg.get("review", {})
    mode = rev.get("mode", "custom")
    if mode == "all":
        return True
    if mode == "none":
        return False
    return bool(rev.get("checkpoints", {}).get(stage_name, False))


def set_stage(project_dir, stage_name, status, artifacts=None):
    project_dir = validate_project_dir(project_dir)
    state_path = os.path.join(project_dir, "state.json")
    with open(state_path) as f:
        state = json.load(f)
    state["stages"][stage_name] = status
    if artifacts:
        state["artifacts"].setdefault(stage_name, {}).update(artifacts)
    with open(state_path, "w") as f:
        json.dump(state, f, indent=2)
    return state


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "init":
        st = init_project(sys.argv[2], sys.argv[3], " ".join(sys.argv[4:]) or "Untitled")
        print(json.dumps(st, indent=2))
    elif len(sys.argv) >= 3 and sys.argv[1] == "validate-storyboard":
        errs = validate_storyboard(sys.argv[2])
        if errs:
            print("Storyboard validation FAILED:", file=sys.stderr)
            for e in errs:
                print(f"  - {e}", file=sys.stderr)
            sys.exit(1)
        print("Storyboard validation PASSED.")
    elif len(sys.argv) >= 5 and sys.argv[1] == "set-stage":
        proj, stage, status = sys.argv[2], sys.argv[3], sys.argv[4]
        if stage == "storyboard" and status in ("done", "completed", "review"):
            errs = validate_storyboard(proj)
            if errs:
                print("Cannot mark storyboard complete; validation FAILED:", file=sys.stderr)
                for e in errs:
                    print(f"  - {e}", file=sys.stderr)
                sys.exit(1)
        st = set_stage(proj, stage, status)
        print(json.dumps(st, indent=2))
    else:
        print(
            "Usage:\n"
            "  pipeline.py init <project_dir> <template> <title>\n"
            "  pipeline.py validate-storyboard <project_dir_or_json>\n"
            "  pipeline.py set-stage <project_dir> <stage> <status>",
            file=sys.stderr,
        )
        sys.exit(2)
