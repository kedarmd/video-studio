#!/usr/bin/env python3
"""Minimal local web UI and headless agent runner for video-studio."""
import http.server
import json
import mimetypes
import os
import shutil
import signal
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse

UI_DIR = os.path.dirname(os.path.abspath(__file__))
STUDIO_ROOT = os.path.dirname(UI_DIR)
PROJECTS_ROOT = os.path.expanduser("~/Videos/studio-projects")
sys.path.insert(0, os.path.join(STUDIO_ROOT, "lib"))
import pipeline

os.makedirs(PROJECTS_ROOT, exist_ok=True)

AGENTS = {
    "agy": {
        "label": "Antigravity (agy)",
        "bin": "agy",
        "build_cmd": lambda prompt, cwd: ["agy", "-p", prompt, "--mode", "auto", "--dangerously-skip-permissions"],
    },
    "codex": {
        "label": "Codex",
        "bin": "codex",
        "build_cmd": lambda prompt, cwd: [
            "codex", "exec", "--skip-git-repo-check",
            "--dangerously-bypass-approvals-and-sandbox", "-C", cwd, prompt,
        ],
    },
}

RUNNING_PROCS = {}
LOCK = threading.Lock()
_NOTIFY_SEEN = {}


def _notify(title, body, urgency="normal"):
    exe = shutil.which("notify-send")
    if not exe:
        return
    try:
        subprocess.Popen(
            [exe, "-a", "video-studio", "-u", urgency, title, body],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def _notify_once(key, title, body, urgency="normal"):
    with LOCK:
        if _NOTIFY_SEEN.get(key):
            return
        _NOTIFY_SEEN[key] = True
    _notify(title, body, urgency=urgency)


def _start_notifier():
    """Background watcher that sends desktop notifications for reviews, exports, and errors."""
    # Seed existing terminal/review states at startup so restarts don't re-notify old runs.
    for name in os.listdir(PROJECTS_ROOT):
        pdir = os.path.join(PROJECTS_ROOT, name)
        st_file = os.path.join(pdir, "state.json")
        if not os.path.isfile(st_file):
            continue
        try:
            st = json.load(open(st_file))
            for k, v in (st.get("stages") or {}).items():
                if v in ("awaiting_review", "blocked", "error", "failed"):
                    _NOTIFY_SEEN[(pdir, k, v)] = True
                if k == "assemble" and v in ("done", "complete"):
                    _NOTIFY_SEEN[(pdir, "export_done")] = True
        except Exception:
            pass

    def _loop():
        while True:
            time.sleep(3)
            with LOCK:
                finished = [
                    (pdir, info["proc"].returncode)
                    for pdir, info in list(RUNNING_PROCS.items())
                    if info["proc"].poll() is not None
                ]
                for pdir, _ in finished:
                    RUNNING_PROCS.pop(pdir, None)
            for pdir, rc in finished:
                if rc not in (0, None):
                    title = os.path.basename(pdir)
                    try:
                        title = json.load(open(os.path.join(pdir, "state.json"))).get("title", title)
                    except Exception:
                        pass
                    _notify("video-studio Error", f"{title}: agent exited with code {rc}", urgency="critical")

            for name in os.listdir(PROJECTS_ROOT):
                pdir = os.path.join(PROJECTS_ROOT, name)
                st_file = os.path.join(pdir, "state.json")
                if not os.path.isfile(st_file):
                    continue
                try:
                    st = json.load(open(st_file))
                except Exception:
                    continue
                title = st.get("title", name)
                stages = st.get("stages") or {}
                for k, v in stages.items():
                    if v == "awaiting_review":
                        _notify_once((pdir, k, v), "Review Required", f"{title}: '{k}' is waiting for your review.")
                    elif v in ("blocked", "error", "failed"):
                        _notify_once((pdir, k, v), "video-studio Error", f"{title}: stage '{k}' is {v}.", urgency="critical")
                    else:
                        # Clear prior review/error key if stage moved forward so future reviews notify again
                        with LOCK:
                            _NOTIFY_SEEN.pop((pdir, k, "awaiting_review"), None)
                            _NOTIFY_SEEN.pop((pdir, k, "blocked"), None)
                            _NOTIFY_SEEN.pop((pdir, k, "error"), None)
                            _NOTIFY_SEEN.pop((pdir, k, "failed"), None)
                if stages.get("assemble") in ("done", "complete") and os.path.isfile(os.path.join(pdir, "export", "final.mp4")):
                    _notify_once((pdir, "export_done"), "Export Complete", f"{title}: final.mp4 is ready.")

    t = threading.Thread(target=_loop, daemon=True)
    t.start()


def spawn_agent(project_dir, agent_id, prompt):
    spec = AGENTS.get(agent_id)
    if not spec:
        raise ValueError(f"Unknown agent: {agent_id}")
    exe = shutil.which(spec["bin"])
    if not exe:
        raise FileNotFoundError(f"Agent CLI '{spec['bin']}' not found on PATH")

    log_path = os.path.join(project_dir, "agent.log")
    cmd = spec["build_cmd"](prompt, project_dir)
    cmd[0] = exe

    with open(log_path, "a", encoding="utf-8") as lf:
        lf.write(f"\n=== Launching {spec['label']}: {' '.join(cmd[:3])} ... ===\n")
        lf.flush()
        proc = subprocess.Popen(
            cmd,
            cwd=project_dir,
            stdout=lf,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    with LOCK:
        RUNNING_PROCS[project_dir] = {"proc": proc, "agent": agent_id}
    return proc.pid


def _kill_project_processes(project_dir):
    """Terminate any running process whose cmdline or cwd belongs to project_dir."""
    norm_dir = os.path.abspath(project_dir)
    my_pid = os.getpid()
    killed = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid == my_pid:
            continue
        try:
            cwd = os.path.realpath(f"/proc/{pid}/cwd")
            cmdline = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\x00", b" ").decode("utf-8", errors="ignore")
            if cwd == norm_dir or cwd.startswith(norm_dir + os.sep) or norm_dir in cmdline:
                os.kill(pid, signal.SIGTERM)
                killed.append(pid)
        except (OSError, PermissionError):
            continue
    return killed


def stop_agent(project_dir):
    with LOCK:
        info = RUNNING_PROCS.pop(project_dir, None)
    stopped = False
    if info:
        proc = info["proc"]
        if proc.poll() is None:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                stopped = True
            except ProcessLookupError:
                pass
    killed = _kill_project_processes(project_dir)
    if killed:
        stopped = True
    log_path = os.path.join(project_dir, "agent.log")
    if os.path.isdir(project_dir):
        with open(log_path, "a", encoding="utf-8") as lf:
            lf.write(f"\n=== Stopped by user (pids: {killed}) ===\n")
    return stopped


def is_running(project_dir):
    with LOCK:
        info = RUNNING_PROCS.get(project_dir)
        if not info:
            return False
        if info["proc"].poll() is None:
            return True
        RUNNING_PROCS.pop(project_dir, None)
        return False


def _list_inputs(project_dir):
    in_dir = os.path.join(project_dir, "inputs")
    if not os.path.isdir(in_dir):
        return []
    items = []
    for fn in sorted(os.listdir(in_dir)):
        fp = os.path.join(in_dir, fn)
        if os.path.isfile(fp):
            st_f = os.stat(fp)
            items.append({
                "name": fn,
                "rel": os.path.join("inputs", fn),
                "path": fp,
                "size": st_f.st_size,
                "mtime": int(st_f.st_mtime),
            })
    return items


def build_prompt(project_dir, template, title, brief, media_path, review_cfg, feedback=None, references="", input_files=None):
    skill = os.path.expanduser("~/.agents/skills/video-studio/SKILL.md")
    if feedback:
        return (
            f"Read {skill} and resume the video-studio project at {project_dir}. "
            f"Review state.json and apply this user feedback: {feedback}"
        )
    inputs_list = input_files or []
    inputs_str = (
        "\n  - " + "\n  - ".join(inputs_list)
        if inputs_list
        else "none"
    )
    return (
        f"Read {skill} and produce a video in project directory {project_dir}.\n"
        f"- Title: {title}\n"
        f"- Template: {template}\n"
        f"- Brief: {brief}\n"
        f"- Reference URLs / Articles: {references or 'none'}\n"
        f"- Uploaded project assets in {project_dir}/inputs/: {inputs_str}\n"
        f"- External source media / target: {media_path or 'none (capture or generate as needed)'}\n"
        f"- Review checkpoints config: {json.dumps(review_cfg)}\n"
        f"STRICT ISOLATION: Generate and store ALL captures, EffectCraft projects/renders, SoundCraft sessions/bounces, overlays, verification frames, and FilmCraft exports strictly inside {project_dir}/ (inputs/, scenes/, graphics/, audio/, verify/, export/). "
        f"Do NOT read, copy, or reuse any files from other projects or from ~/Videos/momentum-intro*.\n"
        f"Follow the template stages and update {project_dir}/state.json as each stage completes. "
        f"If a stage has review enabled, set its status to 'awaiting_review' and stop so the user can review."
    )


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, code=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/":
            html = open(os.path.join(UI_DIR, "index.html"), "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return

        if parsed.path == "/api/config":
            cfg = pipeline.load_config()
            tpl_dir = os.path.join(STUDIO_ROOT, "templates")
            templates = []
            for fn in sorted(os.listdir(tpl_dir)):
                if fn.endswith(".json") and fn != "brand.json":
                    d = json.load(open(os.path.join(tpl_dir, fn)))
                    templates.append({"id": d["template"], "description": d.get("description", "")})
            agents = [
                {"id": k, "label": v["label"], "available": bool(shutil.which(v["bin"]))}
                for k, v in AGENTS.items()
            ]
            return self._send_json({"config": cfg, "templates": templates, "agents": agents})

        if parsed.path == "/api/projects":
            projs = []
            for name in sorted(os.listdir(PROJECTS_ROOT), reverse=True):
                pdir = os.path.join(PROJECTS_ROOT, name)
                st_file = os.path.join(pdir, "state.json")
                if os.path.isfile(st_file):
                    st = json.load(open(st_file))
                    projs.append({"name": name, "dir": pdir, "state": st, "running": is_running(pdir)})
            return self._send_json({"projects": projs})

        if parsed.path == "/api/project":
            pdir = qs.get("dir", [""])[0]
            if not pdir or not os.path.isdir(pdir):
                return self._send_json({"error": "Project not found"}, 404)
            st = json.load(open(os.path.join(pdir, "state.json")))
            log_path = os.path.join(pdir, "agent.log")
            log_tail = ""
            if os.path.exists(log_path):
                log_tail = open(log_path, encoding="utf-8", errors="replace").read()[-8000:]
            files = {"images": [], "audio": [], "video": []}
            for root, _, fns in os.walk(pdir):
                for fn in sorted(fns):
                    fp = os.path.join(root, fn)
                    rel = os.path.relpath(fp, pdir)
                    st_f = os.stat(fp)
                    entry = {"path": fp, "rel": rel, "name": fn, "mtime": int(st_f.st_mtime), "size": st_f.st_size}
                    low = fn.lower()
                    if low.endswith(".png") or low.endswith(".jpg"):
                        files["images"].append(entry)
                    elif low.endswith(".wav") or low.endswith(".mp3"):
                        files["audio"].append(entry)
                    elif low.endswith(".mp4"):
                        files["video"].append(entry)
            storyboard = None
            for sb_name in ("storyboard.json", "storyboard.md"):
                sb_path = os.path.join(pdir, sb_name)
                if os.path.isfile(sb_path):
                    raw_sb = open(sb_path, encoding="utf-8", errors="replace").read()
                    try:
                        storyboard = json.loads(raw_sb) if sb_name.endswith(".json") else raw_sb
                    except Exception:
                        storyboard = raw_sb
                    break
            proj_cfg = pipeline.load_config(pdir)
            proj_agent = proj_cfg.get("agent", "agy")
            return self._send_json({
                "state": st,
                "agent": proj_agent,
                "running": is_running(pdir),
                "log": log_tail,
                "files": files,
                "inputs": _list_inputs(pdir),
                "brief": proj_cfg.get("brief", ""),
                "references": proj_cfg.get("references", ""),
                "media_path": proj_cfg.get("media_path", ""),
                "storyboard": storyboard,
            })

        if parsed.path == "/api/file":
            fp = os.path.abspath(qs.get("path", [""])[0])
            if not fp.startswith(os.path.abspath(PROJECTS_ROOT)) or not os.path.isfile(fp):
                return self._send_json({"error": "Forbidden"}, 403)
            ctype, _ = mimetypes.guess_type(fp)
            size = os.path.getsize(fp)
            start, end = 0, size - 1
            status = 200
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                spec = rng[6:].split(",")[0].strip()
                if "-" in spec:
                    s_part, e_part = spec.split("-", 1)
                    if s_part:
                        start = int(s_part)
                        if e_part:
                            end = min(int(e_part), size - 1)
                    elif e_part:
                        start = max(0, size - int(e_part))
                    if start <= end < size:
                        status = 206
            length = max(0, end - start + 1)
            self.send_response(status)
            self.send_header("Content-Type", ctype or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(length))
            self.send_header("Cache-Control", "no-cache")
            if status == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            try:
                with open(fp, "rb") as f:
                    f.seek(start)
                    rem = length
                    while rem > 0:
                        chunk = f.read(min(1048576, rem))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        rem -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            return

        self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        if parsed.path == "/api/upload":
            pdir = os.path.abspath(qs.get("dir", [""])[0])
            name = os.path.basename(qs.get("name", [""])[0].strip())
            if not pdir.startswith(os.path.abspath(PROJECTS_ROOT) + os.sep) or not os.path.isdir(pdir):
                return self._send_json({"error": "Invalid project dir"}, 400)
            if not name or name in (".", ".."):
                return self._send_json({"error": "Invalid filename"}, 400)
            in_dir = os.path.join(pdir, "inputs")
            os.makedirs(in_dir, exist_ok=True)
            dest = os.path.join(in_dir, name)
            rem = int(self.headers.get("Content-Length", 0))
            with open(dest, "wb") as f:
                while rem > 0:
                    chunk = self.rfile.read(min(1048576, rem))
                    if not chunk:
                        break
                    f.write(chunk)
                    rem -= len(chunk)
            return self._send_json({
                "ok": True,
                "file": {"name": name, "rel": os.path.join("inputs", name), "path": dest, "size": os.path.getsize(dest)},
            })

        body = self._read_json()

        if parsed.path == "/api/create":
            title = (body.get("title") or "Untitled Video").strip()
            slug = "".join(c.lower() if c.isalnum() else "-" for c in title).strip("-") or "video"
            pdir = os.path.join(PROJECTS_ROOT, slug)
            i = 1
            while os.path.exists(pdir):
                i += 1
                pdir = os.path.join(PROJECTS_ROOT, f"{slug}-{i}")

            template = body.get("template", "tech-explainer")
            review_cfg = body.get("review", {"mode": "custom"})

            state = pipeline.init_project(pdir, template, title)
            proj_cfg = pipeline.load_config()
            proj_cfg["review"] = review_cfg
            proj_cfg["brief"] = ""
            proj_cfg["references"] = ""
            proj_cfg["media_path"] = ""
            json.dump(proj_cfg, open(os.path.join(pdir, "studio.config.json"), "w"), indent=2)
            return self._send_json({"dir": pdir, "state": state})

        if parsed.path == "/api/delete-input":
            pdir = os.path.abspath(body.get("dir", ""))
            name = os.path.basename((body.get("name") or "").strip())
            if not pdir.startswith(os.path.abspath(PROJECTS_ROOT) + os.sep) or not os.path.isdir(pdir) or not name:
                return self._send_json({"error": "Invalid request"}, 400)
            fp = os.path.join(pdir, "inputs", name)
            if os.path.isfile(fp):
                os.remove(fp)
            return self._send_json({"deleted": True})

        if parsed.path == "/api/launch":
            pdir = os.path.abspath(body.get("dir", ""))
            if not pdir.startswith(os.path.abspath(PROJECTS_ROOT) + os.sep) or not os.path.isdir(pdir):
                return self._send_json({"error": "Project not found"}, 404)
            st = json.load(open(os.path.join(pdir, "state.json")))
            proj_cfg = pipeline.load_config(pdir)
            agent_id = body.get("agent") or proj_cfg.get("agent", "agy")
            brief = (body.get("brief") or "").strip()
            references = (body.get("references") or "").strip()
            media_path = (body.get("media_path") or "").strip()
            proj_cfg["agent"] = agent_id
            proj_cfg["brief"] = brief
            proj_cfg["references"] = references
            proj_cfg["media_path"] = media_path
            json.dump(proj_cfg, open(os.path.join(pdir, "studio.config.json"), "w"), indent=2)

            input_files = [it["rel"] for it in _list_inputs(pdir)]
            prompt = build_prompt(
                pdir,
                st["template"],
                st["title"],
                brief,
                media_path,
                proj_cfg.get("review", {}),
                references=references,
                input_files=input_files,
            )
            pid = spawn_agent(pdir, agent_id, prompt)
            return self._send_json({"dir": pdir, "pid": pid, "state": st})

        if parsed.path == "/api/start":
            title = (body.get("title") or "Untitled Video").strip()
            slug = "".join(c.lower() if c.isalnum() else "-" for c in title).strip("-") or "video"
            pdir = os.path.join(PROJECTS_ROOT, slug)
            i = 1
            while os.path.exists(pdir):
                i += 1
                pdir = os.path.join(PROJECTS_ROOT, f"{slug}-{i}")

            template = body.get("template", "product-demo")
            agent_id = body.get("agent", "agy")
            brief = body.get("brief", "")
            media_path = body.get("media_path", "")
            review_cfg = body.get("review", {"mode": "all"})

            state = pipeline.init_project(pdir, template, title)
            proj_cfg = pipeline.load_config()
            proj_cfg["review"] = review_cfg
            proj_cfg["agent"] = agent_id
            json.dump(proj_cfg, open(os.path.join(pdir, "studio.config.json"), "w"), indent=2)

            prompt = build_prompt(pdir, template, title, brief, media_path, review_cfg)
            pid = spawn_agent(pdir, agent_id, prompt)
            return self._send_json({"dir": pdir, "pid": pid, "state": state})

        if parsed.path == "/api/review":
            pdir = body.get("dir", "")
            stage = body.get("stage", "")
            action = body.get("action", "approve")
            feedback = body.get("feedback", "")
            if not os.path.isdir(pdir):
                return self._send_json({"error": "Project not found"}, 404)

            proj_cfg = pipeline.load_config(pdir)
            agent_id = body.get("agent") or proj_cfg.get("agent", "agy")
            if action == "approve" and stage:
                pipeline.set_stage(pdir, stage, "approved")
                msg = f"Stage '{stage}' is approved. Continue with the next pending stage."
            else:
                msg = f"User requested changes on stage '{stage}': {feedback}"

            st = json.load(open(os.path.join(pdir, "state.json")))
            prompt = build_prompt(pdir, st["template"], st["title"], "", "", proj_cfg.get("review", {}), feedback=msg)
            pid = spawn_agent(pdir, agent_id, prompt)
            return self._send_json({"pid": pid, "state": st})

        if parsed.path == "/api/continue":
            pdir = body.get("dir", "")
            if not os.path.isdir(pdir):
                return self._send_json({"error": "Project not found"}, 404)
            proj_cfg = pipeline.load_config(pdir)
            agent_id = body.get("agent") or proj_cfg.get("agent", "agy")
            note = (body.get("prompt") or "").strip()
            st = json.load(open(os.path.join(pdir, "state.json")))
            skill = os.path.expanduser("~/.agents/skills/video-studio/SKILL.md")
            msg = (
                f"Read {skill} and execute the next pending/incomplete stage of the video-studio project at {pdir}. "
                f"Check {pdir}/state.json and {pdir}/storyboard.json, then perform all work for the current stage "
                f"(do not just check status or stop early unless blocked or pausing for a configured review checkpoint)."
                + (f"\nUser instructions: {note}" if note else "")
            )
            pid = spawn_agent(pdir, agent_id, msg)
            return self._send_json({"pid": pid, "state": st})

        if parsed.path == "/api/stop":
            pdir = body.get("dir", "")
            stopped = stop_agent(pdir)
            return self._send_json({"stopped": stopped})

        if parsed.path == "/api/delete":
            pdir = os.path.abspath(body.get("dir", ""))
            delete_files = bool(body.get("delete_files", True))
            if not pdir.startswith(os.path.abspath(PROJECTS_ROOT) + os.sep) or not os.path.isdir(pdir):
                return self._send_json({"error": "Invalid project dir"}, 400)
            stop_agent(pdir)
            if delete_files:
                shutil.rmtree(pdir)
            else:
                st_file = os.path.join(pdir, "state.json")
                if os.path.exists(st_file):
                    os.replace(st_file, os.path.join(pdir, "state.archived.json"))
            return self._send_json({"deleted": True, "deleted_files": delete_files})

        self._send_json({"error": "Not found"}, 404)


if __name__ == "__main__":
    _start_notifier()
    port = int(os.environ.get("VIDEO_STUDIO_PORT", "8765"))
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer(("127.0.0.1", port), Handler) as httpd:
        print(f"video-studio UI listening on http://127.0.0.1:{port}")
        httpd.serve_forever()
