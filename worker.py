#!/usr/bin/env python3
"""Mac worker for the hosted Job Apply app.

Polls the Vercel app for queued jobs, runs them here with the Claude Code CLI (your login, your Chrome),
then uploads the results. Also pulls status / "contacted" edits made on the website back into local files.

Config: .worker.env next to this file:
  APP_URL=https://<your-app>.vercel.app
  WORKER_TOKEN=<same value as the Vercel env var>
Run:  python3 worker.py
"""
import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import discover  # noqa: E402
from jobhunt_config import CONFIG  # noqa: E402
import server  # noqa: E402  (reuse: ALLOWED_TOOLS, SKILL_DIR, app_dirs, app_summary, summarize_event, open_terminal)

POLL = 5
SYNC_EVERY = 60
DISCOVER_HOUR = int(CONFIG["discover_hour"])  # local time; the daily role search runs once a day after this hour


def load_env():
    env = {}
    p = ROOT / ".worker.env"
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    env.update({k: v for k, v in os.environ.items() if k in ("APP_URL", "WORKER_TOKEN")})
    if not env.get("APP_URL") or not env.get("WORKER_TOKEN"):
        sys.exit("Set APP_URL and WORKER_TOKEN in .worker.env")
    return env["APP_URL"].rstrip("/"), env["WORKER_TOKEN"]


APP_URL, TOKEN = load_env()


def call(op, **data):
    req = urllib.request.Request(
        f"{APP_URL}/api/worker", data=json.dumps({"op": op, **data}).encode(), method="POST",
        headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json",
                 "User-Agent": "job-apply-worker"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------- sync ----------
_last_hash = {}


def folder_hash(d: Path):
    h = hashlib.sha1()
    for f in sorted(d.iterdir()):
        if f.is_file():
            st = f.stat()
            h.update(f"{f.name}:{st.st_size}:{st.st_mtime}".encode())
    return h.hexdigest()


def sync_folder(d: Path, force=False):
    h = folder_hash(d)
    if not force and _last_hash.get(d.name) == h:
        return
    app = server.app_summary(d)
    pdfs = {}
    for name in app["files"]:
        if name.lower().endswith((".pdf", ".png")):
            data = (d / name).read_bytes()
            if len(data) < 1_500_000:
                pdfs[name] = base64.b64encode(data).decode()
    call("sync", app=app, pdfs=pdfs)
    _last_hash[d.name] = h
    log("synced", d.name)


def sync_all(force=False):
    for d in server.app_dirs():
        try:
            sync_folder(d, force)
        except Exception as e:  # keep going on one bad folder
            log("sync failed", d.name, e)


def pull_overlays():
    """Apply website edits (status, contacted) to local files so the tracker stays the source of truth."""
    overlays = call("overlays").get("overlays", {})
    for folder, o in overlays.items():
        d = server.APPS / folder
        if not d.is_dir():
            continue
        meta_p, people_p = d / "meta.json", d / "people.json"
        if o.get("status") and meta_p.exists():
            meta = server.read_json(meta_p, {})
            if meta.get("status") != o["status"]:
                meta["status"] = o["status"]
                meta_p.write_text(json.dumps(meta, indent=2))
        if o.get("contacted") and people_p.exists():
            people = server.read_json(people_p, [])
            changed = False
            for idx, val in o["contacted"].items():
                i = int(idx)
                if i < len(people) and people[i].get("contacted") != val:
                    people[i]["contacted"] = val
                    changed = True
            if changed:
                people_p.write_text(json.dumps(people, indent=2))


# ---------- jobs ----------
CHAT_PROMPT = """You are {name}'s job-application assistant, answering a chat message they sent from the web app.
Application folder: {folder}
First read {skill} (its hard rules apply: facts only from profile/master_profile.md, follow the profile's writing
rules, never submit an application, never send messages) and the folder's files you need.

Do what they ask for THIS application: edit resume.json / cover.json / people.json / outreach.md / answers.md / meta.json.
- After changing resume.json or cover.json, re-render with
  python3 render.py resume <folder>/resume.json <folder>/{resume_file}   (or: render.py cover ... {cover_file})
  and make sure the resume is still 2 pages.
- If they state a new or corrected fact about themselves, also update profile/master_profile.md so future
  applications use it.
- If they ask a question, answer it from the files.
- For anything on the application form, tell them to use "Fill form" in the Apply tab.

Recent conversation:
{{history}}

Their message: {{text}}

Your final message is shown to them in the chat: 1 to 4 short sentences on what you changed (or the answer), and
anything you could not do. Plain text, no markdown headings."""


def grab_screenshot(d, since, name):
    """Headless runs often cannot copy files, so save Chrome's latest screenshot for the app ourselves."""
    out = d / name
    if out.exists() and out.stat().st_mtime >= since:
        return
    shots = [p for p in Path(tempfile.gettempdir()).glob("claude-chrome-screenshots-*/*")
             if p.suffix.lower() in (".jpg", ".jpeg", ".png") and p.stat().st_mtime >= since]
    if not shots:
        return
    src = max(shots, key=lambda p: p.stat().st_mtime)
    subprocess.run(["sips", "-s", "format", "png", str(src), "--out", str(out)], capture_output=True)
    log("saved", name, "from", src.name)


FOCUS_SCRIPT = """
on run argv
  set needle to item 1 of argv
  tell application "Google Chrome"
    repeat with w in windows
      set i to 0
      repeat with t in tabs of w
        set i to i + 1
        if (URL of t) contains needle then
          set active tab index of w to i
          set index of w to 1
          activate
          return "found"
        end if
      end repeat
    end repeat
  end tell
  return "missing"
end run
"""


CLOSE_SCRIPT = """
on run argv
  set needle to item 1 of argv
  set n to 0
  tell application "Google Chrome"
    repeat with w in windows
      repeat with t in (tabs of w whose URL contains needle)
        close t
        set n to n + 1
      end repeat
    end repeat
  end tell
  return n
end run
"""


def close_chrome_tabs(url):
    """Close earlier copies of this form so a fresh fill never leaves two tabs behind."""
    needle = (url or "").split("?")[0].split("#")[0].rstrip("/")
    if needle:
        r = subprocess.run(["osascript", "-e", CLOSE_SCRIPT, needle], capture_output=True, text=True)
        log("closed old form tabs:", r.stdout.strip() or r.stderr.strip()[:200])


def form_url(d):
    return (server.read_json(d / "form_state.json", {}) or {}).get("url") or server.read_json(d / "meta.json", {}).get("apply_url", "")


def focus_chrome_tab(url):
    """Bring the Chrome tab holding this application form to the front. True if found."""
    needle = (url or "").split("?")[0].split("#")[0].rstrip("/")
    if not needle:
        return False
    r = subprocess.run(["osascript", "-e", FOCUS_SCRIPT, needle], capture_output=True, text=True)
    if r.returncode != 0:
        log("focus failed", r.stderr.strip()[:200])
    return r.stdout.strip() == "found"


def run_claude(job, prompt):
    cmd = ["claude", "-p", prompt, "--chrome", "--strict-mcp-config", "--permission-mode", "dontAsk",
           "--allowedTools", *server.ALLOWED_TOOLS, "--add-dir", str(server.SKILL_DIR),
           "--output-format", "stream-json", "--verbose"]
    server.RUNS_DIR.mkdir(parents=True, exist_ok=True)
    before = {d.name for d in server.app_dirs()}
    started = time.time()
    pending, last_push, result = [], time.time(), ""
    with open(server.RUNS_DIR / f"web_{job['id']}.log", "w") as logf:
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in proc.stdout:
            logf.write(line)
            if line.startswith("{") and '"type":"result"' in line:
                try:
                    result = json.loads(line).get("result") or result
                except Exception:
                    pass
            s = server.summarize_event(line)
            if s is None and not line.startswith("{") and line.strip():
                s = line.strip()[:300]
            if s:
                pending.append(s[:1500])
            if pending and time.time() - last_push > 3:
                try:
                    if call("update", id=job["id"], progress=pending).get("stop"):
                        proc.terminate()
                        pending = ["Stopped from the website."]
                except Exception as e:
                    log("update failed", e)
                pending, last_push = [], time.time()
        proc.wait()
    new = sorted({d.name for d in server.app_dirs()} - before)
    folder = job.get("folder") or (new[-1] if new else None)
    if folder and job.get("kind") in ("fill", "submit"):
        grab_screenshot(server.APPS / folder, started, "confirmation.png" if job["kind"] == "submit" else "form.png")
    if folder:
        sync_folder(server.APPS / folder, force=True)
    status = "done" if proc.returncode == 0 else f"failed ({proc.returncode})"
    call("update", id=job["id"], progress=pending, status=status, folder=folder)
    log("job", job["id"], status, folder)
    return proc.returncode, result


def handle(job):
    log("job", job["id"], job["kind"])
    kind = job["kind"]
    if kind == "new":
        text = job["input"].strip()
        if text.startswith("http://") or text.startswith("https://"):
            arg = text.split()[0]
        else:
            server.RUNS_DIR.mkdir(parents=True, exist_ok=True)
            p = server.RUNS_DIR / f"pasted_jd_{job['id']}.md"
            p.write_text(text)
            arg = str(p)
        run_claude(job, f"/apply-job {arg} --no-apply")
    elif kind == "people":
        d = server.APPS / job["folder"]
        if not d.is_dir():
            return call("update", id=job["id"], status="failed (folder not on this Mac)")
        run_claude(job, f"/apply-job --people-only {d}")
    elif kind == "apply":
        d = server.APPS / job["folder"]
        server.open_terminal(f"cd {server.shlex.quote(str(ROOT))} && claude --chrome "
                             f"{server.shlex.quote('/apply-job --apply ' + str(d))}")
        call("update", id=job["id"], status="done",
             progress=["Opened Terminal on your Mac. Claude fills the form and waits for your OK before submit."])
    elif kind in ("fill", "submit"):
        d = server.APPS / job["folder"]
        if not d.is_dir():
            return call("update", id=job["id"], status="failed (folder not on this Mac)")
        answers = job.get("answers") or {}
        (d / "form_answers.json").write_text(json.dumps(answers, indent=2))
        if job.get("remember") and answers:
            sp = ROOT / "profile" / "standard_answers.json"
            std = server.read_json(sp, {})
            std.update(answers)
            sp.write_text(json.dumps(std, indent=2))
        close_chrome_tabs(form_url(d))
        run_claude(job, f"/apply-job --{kind} {d}")
    elif kind == "show":
        d = server.APPS / job["folder"]
        if not d.is_dir():
            return call("update", id=job["id"], status="failed (folder not on this Mac)")
        url = form_url(d)
        if focus_chrome_tab(url):
            return call("update", id=job["id"], status="done",
                        progress=["The filled form is now in front in Chrome on your Mac."])
        call("update", id=job["id"], progress=["The filled form tab was closed, so I am filling it again first."])
        (d / "form_answers.json").write_text(json.dumps(job.get("answers") or {}, indent=2))
        run_claude({**job, "kind": "fill"}, f"/apply-job --fill {d}")
        focus_chrome_tab(url)
    elif kind == "chat":
        d = server.APPS / job["folder"]
        if not d.is_dir():
            call("chat", folder=job["folder"], text="That application folder is not on this Mac.")
            return call("update", id=job["id"], status="failed (folder not on this Mac)")
        hist = "\n".join(f"{m['role']}: {m['text']}" for m in job.get("history") or [])
        prompt = CHAT_PROMPT.format(name=CONFIG["name"], skill=server.SKILL_DIR / "SKILL.md", resume_file=CONFIG["resume_file"],
                                    cover_file=CONFIG["cover_file"], folder=d).format(history=hist or "(none)", text=job["text"])
        code, result = run_claude(job, prompt)
        call("chat", folder=job["folder"],
             text=(result or "").strip() or ("Done." if code == 0 else "Something went wrong; check the run log on the Mac."))
    elif kind == "discover":
        run_discover(job)
    else:
        call("update", id=job["id"], status="failed (unknown kind)")


def push_roles(stats=None):
    roles = discover.rj(discover.MATCHES, [])
    st = discover.rj(discover.STATE, {})
    meta = {"lastRun": st.get("lastRun"), "lastDate": st.get("lastDate"), "boards": len(discover.rj(discover.WATCH, [])),
            "stats": stats or st.get("stats", {}), "newToday": sum(1 for r in roles if r.get("found") == st.get("lastDate")),
            "profileUpdated": int(mp.stat().st_mtime * 1000) if (mp := ROOT / "profile" / "master_profile.md").exists() else None}
    call("roles", roles=[{k: v for k, v in r.items() if k != "desc"} for r in roles], meta=meta)


def run_discover(job):
    def say(msg):
        log("discover:", msg)
        call("update", id=job["id"], progress=[msg])
    local = discover.rj(discover.SEARCH, {})
    local["updated"] = int(discover.SEARCH.stat().st_mtime * 1000)
    r = call("search", set=local)
    search = r.get("search") or local
    if search.get("updated") != local["updated"]:
        discover.wj(discover.SEARCH, {k: v for k, v in search.items() if k not in ("add_companies", "updated")})
    if search.get("add_companies"):
        added = discover.add_companies(search["add_companies"])
        say(f"Added to the watchlist: {', '.join(added) if added else 'none (no public job board found)'}.")
        call("search", clearAdd=True)
    stats = discover.collect(search, progress=say)
    scores_before = discover.SCORES.stat().st_mtime if discover.SCORES.exists() else 0
    known = {m["id"]: m for m in discover.rj(discover.MATCHES, [])}
    feedback = [f"{known.get(rid, {}).get('company', '?')} - {known.get(rid, {}).get('title', rid)}: "
                f"{v.get('reason') or 'no reason given'}"
                for rid, v in (r.get("state") or {}).items() if v.get("state") == "dismissed"]
    run_claude(job, discover.score_prompt(feedback))  # always: the web-search step looks beyond the watchlist
    if discover.SCORES.exists() and discover.SCORES.stat().st_mtime > scores_before:
        roles, new, added = discover.merge_scores()
        stats.update(new_roles=new, companies_added=added)
    else:
        stats.update(new_roles=0, scoring_failed=True)
    today = time.strftime("%Y-%m-%d")
    discover.wj(discover.STATE, {**discover.rj(discover.STATE, {}), "lastRun": int(time.time() * 1000),
                                 "lastDate": today, "stats": stats})
    push_roles(stats)
    hi = sum(1 for x in discover.rj(discover.MATCHES, []) if x.get("found") == today and x.get("score", 0) >= search.get("min_score", 6))
    call("update", id=job["id"], progress=[f"{stats.get('new_roles', 0)} new roles scored, {hi} at your minimum score or higher."])


def maybe_schedule_discover():
    st = discover.rj(discover.STATE, {})
    today = time.strftime("%Y-%m-%d")
    if time.localtime().tm_hour >= DISCOVER_HOUR and st.get("lastDate") != today and st.get("queuedDate") != today:
        call("enqueue", kind="discover")
        discover.wj(discover.STATE, {**st, "queuedDate": today})
        log("queued the daily role search")


def main():
    log(f"Worker connected to {APP_URL}")
    sync_all(force=True)
    try:
        push_roles()
    except Exception as e:
        log("roles push failed", e)
    last_sync = time.time()
    while True:
        try:
            job = call("claim").get("job")
            if job:
                try:
                    handle(job)
                except Exception as e:
                    log("job error", e)
                    call("update", id=job["id"], status=f"failed ({e})"[:200])
            if time.time() - last_sync > SYNC_EVERY:
                maybe_schedule_discover()
                pull_overlays()
                sync_all()
                last_sync = time.time()
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            log("network", e)
        except Exception as e:
            log("error", e)
        time.sleep(POLL)


if __name__ == "__main__":
    main()
