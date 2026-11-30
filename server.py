#!/usr/bin/env python3
"""Local web interface for the apply-job tool.

Run:  python3 server.py   then open http://127.0.0.1:8765
Binds to localhost only. Generation runs through the Claude Code CLI (`claude -p "/apply-job ..."`),
so it uses your Claude Code login; no API key needed.
"""
import json
import mimetypes
import os
import re
import shlex
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
APPS = ROOT / "applications"
RUNS_DIR = APPS / "_runs"
UI = ROOT / "ui" / "index.html"
SKILL_DIR = Path.home() / ".claude" / "skills" / "apply-job"
PORT = int(os.environ.get("PORT", "8765"))

ALLOWED_TOOLS = [
    "Read", "Write", "Edit", "Glob", "Grep", "WebSearch", "WebFetch", "Agent", "Skill", "ToolSearch",
    "Bash(python3:*)", "Bash(pdftotext:*)", "Bash(pdfinfo:*)", "Bash(pdftoppm:*)", "Bash(mkdir:*)",
    "Bash(ls:*)", "Bash(cat:*)", "Bash(date:*)", "Bash(cp:*)",
    "mcp__claude-in-chrome",
]

RUNS = {}  # id -> dict
LOCK = threading.Lock()


def app_dirs():
    if not APPS.exists():
        return []
    return sorted([p for p in APPS.iterdir() if p.is_dir() and not p.name.startswith("_")], reverse=True)


def read_json(p, default):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return default


def app_summary(d: Path):
    meta = read_json(d / "meta.json", {})
    if not meta:
        parts = d.name.split("_", 2)
        meta = {"company": parts[1] if len(parts) > 1 else d.name, "role": parts[2] if len(parts) > 2 else "",
                "status": "in progress"}
    people = read_json(d / "people.json", [])
    files = sorted(f.name for f in d.iterdir() if f.is_file() and not f.name.startswith("."))
    pdfs = [f for f in files if f.lower().endswith(".pdf")]
    meta.setdefault("resume_pdf", next((f for f in pdfs if "cover" not in f.lower()), None))
    meta.setdefault("cover_pdf", next((f for f in pdfs if "cover" in f.lower()), None))
    texts = {}
    for name in ("fit.md", "jd.md", "outreach.md", "answers.md"):
        if (d / name).exists():
            texts[name] = (d / name).read_text()[:60000]
    form = read_json(d / "form_state.json", None)
    return {"folder": d.name, "meta": meta, "people": people, "files": files, "texts": texts, "form": form,
            "mtime": d.stat().st_mtime}


def summarize_event(line):
    """Turn a stream-json line into a short human progress string (or None)."""
    try:
        ev = json.loads(line)
    except Exception:
        return None
    t = ev.get("type")
    if t == "assistant":
        out = []
        for c in ev.get("message", {}).get("content", []):
            if c.get("type") == "text" and c.get("text", "").strip():
                out.append(c["text"].strip()[:400])
            elif c.get("type") == "tool_use":
                inp = c.get("input", {})
                hint = inp.get("description") or inp.get("query") or inp.get("url") or inp.get("file_path") \
                    or inp.get("command") or inp.get("prompt", "")
                out.append(f"→ {c.get('name')}: {str(hint)[:140]}")
        return "\n".join(out) or None
    if t == "result":
        return f"Done ({ev.get('subtype')}). " + str(ev.get("result", ""))[:1500]
    return None


def start_run(kind, prompt, folder=None):
    rid = uuid.uuid4().hex[:8]
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = RUNS_DIR / f"{rid}.log"
    cmd = ["claude", "-p", prompt, "--chrome", "--strict-mcp-config", "--permission-mode", "dontAsk",
           "--allowedTools", *ALLOWED_TOOLS, "--add-dir", str(SKILL_DIR),
           "--output-format", "stream-json", "--verbose"]
    before = {d.name for d in app_dirs()}
    run = {"id": rid, "kind": kind, "prompt": prompt[:300], "folder": folder, "status": "running",
           "started": time.time(), "progress": [], "log": str(log_path)}
    with LOCK:
        RUNS[rid] = run

    def worker():
        with open(log_path, "w") as log:
            proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            run["pid"] = proc.pid
            for line in proc.stdout:
                log.write(line)
                log.flush()
                s = summarize_event(line)
                if s is None and not line.startswith("{") and line.strip():
                    s = line.strip()[:300]
                if s:
                    with LOCK:
                        run["progress"].append(s)
                        run["progress"] = run["progress"][-200:]
            proc.wait()
        new = [d for d in {x.name for x in app_dirs()} - before]
        with LOCK:
            if run["status"] != "stopped":
                run["status"] = "done" if proc.returncode == 0 else f"failed ({proc.returncode})"
            if new and not run["folder"]:
                run["folder"] = sorted(new)[-1]
            run["ended"] = time.time()

    threading.Thread(target=worker, daemon=True).start()
    return run


def safe_folder(name):
    if not name or "/" in name or name.startswith(".") or not (APPS / name).is_dir():
        raise ValueError("bad folder")
    return APPS / name


def open_terminal(command):
    script = f'tell application "Terminal"\nactivate\ndo script {json.dumps(command)}\nend tell'
    subprocess.Popen(["osascript", "-e", script])


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else (json.dumps(body) if ctype == "application/json" else body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            return self.send(200, UI.read_bytes(), "text/html; charset=utf-8")
        if path == "/api/apps":
            return self.send(200, [app_summary(d) for d in app_dirs()])
        if path == "/api/runs":
            with LOCK:
                return self.send(200, sorted(RUNS.values(), key=lambda r: -r["started"]))
        m = re.match(r"^/files/([^/]+)/([^/]+)$", path)
        if m:
            try:
                d = safe_folder(unquote(m.group(1)))
            except ValueError:
                return self.send(404, {"error": "not found"})
            f = d / unquote(m.group(2))
            if "/" in unquote(m.group(2)) or not f.is_file():
                return self.send(404, {"error": "not found"})
            ctype = mimetypes.guess_type(f.name)[0] or "text/plain"
            if ctype.startswith("text/") or f.suffix in (".md", ".json", ".csv"):
                ctype = "text/plain; charset=utf-8"
            return self.send(200, f.read_bytes(), ctype)
        return self.send(404, {"error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        try:
            b = self.body()
            if path == "/api/run":
                text = (b.get("input") or "").strip()
                if not text:
                    return self.send(400, {"error": "paste a job link or description"})
                if re.match(r"^https?://\S+$", text):
                    arg = text
                else:
                    RUNS_DIR.mkdir(parents=True, exist_ok=True)
                    jd = RUNS_DIR / f"pasted_jd_{int(time.time())}.md"
                    jd.write_text(text)
                    arg = str(jd)
                return self.send(200, start_run("new", f"/apply-job {arg} --no-apply"))
            if path == "/api/people":
                d = safe_folder(b.get("folder"))
                return self.send(200, start_run("people", f"/apply-job --people-only {d}", d.name))
            if path == "/api/apply":
                d = safe_folder(b.get("folder"))
                open_terminal(f"cd {shlex.quote(str(ROOT))} && claude --chrome {shlex.quote('/apply-job --apply ' + str(d))}")
                return self.send(200, {"ok": True})
            if path == "/api/reveal":
                d = safe_folder(b.get("folder"))
                subprocess.Popen(["open", str(d)])
                return self.send(200, {"ok": True})
            if path == "/api/status":
                d = safe_folder(b.get("folder"))
                meta = read_json(d / "meta.json", {})
                meta["status"] = b.get("status", meta.get("status"))
                (d / "meta.json").write_text(json.dumps(meta, indent=2))
                return self.send(200, meta)
            if path == "/api/person":
                d = safe_folder(b.get("folder"))
                people = read_json(d / "people.json", [])
                i = int(b.get("index"))
                people[i]["contacted"] = b.get("contacted")
                (d / "people.json").write_text(json.dumps(people, indent=2))
                return self.send(200, people[i])
            if path == "/api/stop":
                with LOCK:
                    run = RUNS.get(b.get("id"))
                if run and run.get("pid") and run["status"] == "running":
                    os.kill(run["pid"], 15)
                    run["status"] = "stopped"
                return self.send(200, {"ok": True})
        except (ValueError, KeyError, IndexError) as e:
            return self.send(400, {"error": str(e)})
        return self.send(404, {"error": "not found"})


if __name__ == "__main__":
    APPS.mkdir(exist_ok=True)
    print(f"Job Apply running at http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
