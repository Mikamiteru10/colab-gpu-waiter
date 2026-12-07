"""colab-wait: wait for a Google Colab GPU with the official Colab CLI, then run a job on it unattended.

It only drives the official `colab` command (pip/uv package `google-colab-cli`); it never touches your
Google sign-in. One Google account, one session name per waiter.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

__version__ = "0.1.0"

STATE = Path(os.environ.get("COLAB_WAIT_HOME", str(Path.home() / ".colab-wait")))
REMOTE = "/content/colab_wait"   # working folder on the Colab VM
MIN_EVERY = 5                    # minutes: lowest allowed interval between attempts (be polite to the service)
COLAB = os.environ.get("COLAB_WAIT_COLAB_BIN", "colab")
MINUTE = 1 if os.environ.get("COLAB_WAIT_TEST_SECONDS") else 60   # tests only: treat minutes as seconds

# exit codes
OK, JOB_FAILED, JOB_STOPPED, SESSION_LOST = 0, 1, 2, 3
NOT_ACQUIRED, OUTSIDE_WINDOW, BUSY, GAVE_UP, NO_CLI = 10, 11, 12, 13, 127


# ----------------------------------------------------------------------------------------------- helpers
def now() -> str:
    return dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def log(msg: str) -> None:
    line = f"[{now()}] {msg}"
    print(line, flush=True)
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / "colab-wait.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def colab(args: list[str], timeout: int, stdin: str | None = None, assign_retries_zero: bool = False) -> tuple[int, str]:
    """Run the official Colab CLI with a hard time limit. Returns (exit code, stdout+stderr)."""
    env = dict(os.environ)
    if assign_retries_zero:
        env["COLAB_CLI_ASSIGN_RETRIES"] = "0"   # one assignment request per attempt; we do the waiting ourselves
    try:
        p = subprocess.run([COLAB, *args], input=stdin, capture_output=True, text=True, timeout=timeout, env=env)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout} s"
    except FileNotFoundError:
        print(f"'{COLAB}' not found. Install the official Colab CLI first:  uv tool install google-colab-cli"
              "  (or: pip install google-colab-cli), then sign in once by running:  colab sessions", file=sys.stderr)
        sys.exit(NO_CLI)


def tail(text: str, n: int = 3) -> str:
    lines = [l for l in text.strip().splitlines() if l.strip()]
    return " | ".join(lines[-n:])


def parse_window(spec: str | None) -> list[tuple[int, int]]:
    """'06:00-11:00,14:00-20:00' -> [(360, 660), (840, 1200)] minutes after midnight (a range may wrap midnight)."""
    out = []
    for part in (spec or "").split(","):
        part = part.strip()
        if not part:
            continue
        a, b = part.split("-")
        to_min = lambda s: int(s.split(":")[0]) * 60 + int(s.split(":")[1])
        out.append((to_min(a), to_min(b)))
    return out


def in_window(spec: str | None, tz: str | None) -> bool:
    ranges = parse_window(spec)
    if not ranges:
        return True
    if tz:
        from zoneinfo import ZoneInfo
        t = dt.datetime.now(ZoneInfo(tz))
    else:
        t = dt.datetime.now()
    m = t.hour * 60 + t.minute
    return any((a <= m < b) if a <= b else (m >= a or m < b) for a, b in ranges)


class Lock:
    """One attempt at a time per session (a scheduled attempt and a manual one never overlap)."""

    def __init__(self, name: str, stale_s: int = 7200):
        self.path, self.stale_s, self.held = STATE / f"{name}.lock", stale_s, False

    def __enter__(self):
        STATE.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                self.held = True
                return self
            except FileExistsError:
                if time.time() - self.path.stat().st_mtime > self.stale_s:
                    self.path.unlink(missing_ok=True)   # left behind by a crashed attempt
                    continue
                return self
        return self

    def __exit__(self, *exc):
        if self.held:
            self.path.unlink(missing_ok=True)


def notify(title: str, msg: str, cmd: str | None = None) -> None:
    """Best-effort desktop notification (Windows, WSL, macOS, Linux) plus an optional user command."""
    log(f"NOTIFY {title}: {msg}")
    try:
        if cmd:
            subprocess.run(cmd, shell=True, timeout=60, env={**os.environ, "COLAB_WAIT_TITLE": title, "COLAB_WAIT_MESSAGE": msg})
        system, release = platform.system(), platform.release().lower()
        q = lambda s: s.replace("'", "''")
        ps_script = ("Add-Type -AssemblyName System.Windows.Forms; $n=New-Object System.Windows.Forms.NotifyIcon; "
                     "$n.Icon=[System.Drawing.SystemIcons]::Information; $n.Visible=$true; "
                     f"$n.ShowBalloonTip(30000,'{q(title)}','{q(msg)}',[System.Windows.Forms.ToolTipIcon]::Info); "
                     "Start-Sleep -Seconds 30; $n.Dispose()")
        if system == "Windows":
            subprocess.Popen(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script])
        elif system == "Linux" and "microsoft" in release and shutil.which("powershell.exe"):
            subprocess.Popen(["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script])
        elif system == "Darwin":
            subprocess.run(["osascript", "-e", f'display notification {json.dumps(msg)} with title {json.dumps(title)}'], timeout=30)
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", title, msg], timeout=30)
    except Exception as e:  # a notification must never break the run
        log(f"(notification failed: {e})")


def marker(session: str) -> Path:
    return STATE / f"grabbed-{session}.json"


def session_alive(session: str) -> bool:
    rc, _ = colab(["status", "-s", session], timeout=120)
    return rc == 0


# ----------------------------------------------------------------------------------------------- grab
def attempt(gpus: list[str], session: str, high_mem: bool) -> str | None:
    """One pass over the GPU list. Returns the GPU obtained, or None."""
    for g in gpus:
        args = ["new", "-s", session, "--gpu", g] + (["--high-mem"] if high_mem else [])
        rc, out = colab(args, timeout=600, assign_retries_zero=True)
        log(f"  new --gpu {g}: exit {rc} | {tail(out)}")
        if rc == 0:
            return g
    return None


def grab_once(a) -> int:
    gpus = [g.strip() for g in a.gpus.split(",") if g.strip()]
    if not a.now and not in_window(a.window, a.tz):
        log(f"outside window {a.window} ({a.tz or 'local time'}), skip")
        return OUTSIDE_WINDOW
    with Lock(a.session) as lk:
        if not lk.held:
            log("another attempt for this session is still running, skip")
            return BUSY
        m = marker(a.session)
        if m.exists():
            if session_alive(a.session):
                log(f"session '{a.session}' already holds a VM ({json.loads(m.read_text()).get('gpu')}); nothing to do")
                return OK
            m.rename(m.with_suffix(f".lost-{int(time.time())}.json"))
            log(f"session '{a.session}' from an earlier grab is gone; trying again")
        log(f"attempt: gpus={gpus} session={a.session}")
        g = attempt(gpus, a.session, a.high_mem)
        if not g:
            log("  not acquired")
            return NOT_ACQUIRED
        _, st = colab(["status", "-s", a.session], timeout=120)
        m.write_text(json.dumps({"gpu": g, "session": a.session, "time": now(), "status": st}, indent=1))
        log(f"ACQUIRED {g} as session '{a.session}'")
        notify(f"Colab: {g} acquired", f"session '{a.session}'" + (f", starting {a.then_run}" if a.then_run else ""), a.notify_cmd)
        return OK


def cmd_grab(a) -> int:
    rc = grab_once(a)
    if rc == OK and a.then_run:
        return run_job(a)
    return rc


def cmd_watch(a) -> int:
    every = max(a.every, MIN_EVERY)
    if every != a.every:
        log(f"--every raised to {MIN_EVERY} min (lowest allowed)")
    deadline = time.time() + a.max_hours * 3600 if a.max_hours else None
    regrabs = 0
    while True:
        rc = grab_once(a)
        if rc == OK:
            if not a.then_run:
                return OK
            rc = run_job(a)
            if rc == SESSION_LOST and regrabs < a.regrab:
                regrabs += 1
                log(f"session lost; waiting for a new VM (re-grab {regrabs}/{a.regrab}); the job resumes from the synced files")
                continue
            return rc
        if deadline and time.time() > deadline:
            log(f"gave up after {a.max_hours} h")
            notify("Colab: gave up waiting", f"no {a.gpus} in {a.max_hours} h", a.notify_cmd)
            return GAVE_UP
        time.sleep(every * MINUTE)


# ----------------------------------------------------------------------------------------------- run
def remote_py(session: str, code: str, timeout: int = 150) -> tuple[int, str]:
    return colab(["exec", "-s", session], timeout=timeout, stdin=code)


def probe(session: str) -> dict | None:
    code = (
        "import json, os\n"
        f"d = '{REMOTE}'\n"
        "pid = open(d + '/pid').read().strip() if os.path.exists(d + '/pid') else ''\n"
        "ec = open(d + '/exitcode').read().strip() if os.path.exists(d + '/exitcode') else None\n"
        "print('CW_PROBE ' + json.dumps({'started': bool(pid), 'alive': bool(pid) and os.path.exists('/proc/' + pid), 'exit': ec}))\n"
    )
    rc, out = remote_py(session, code)
    for line in out.splitlines():
        if line.startswith("CW_PROBE "):
            return json.loads(line[len("CW_PROBE "):])
    return None


def local_copy(out_dir: Path, remote_path: str) -> Path:
    return out_dir / Path(remote_path.rstrip("/")).name


def pull(session: str, sync: list[str], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    colab(["download", "-s", session, f"{REMOTE}/job.log", str(out_dir / "job.log")], timeout=300)
    for r in sync:
        colab(["download", "-s", session, r, str(local_copy(out_dir, r))], timeout=900)


def seed(session: str, sync: list[str], out_dir: Path) -> None:
    """On a new VM, put back the files pulled earlier so a resumable job skips finished work."""
    have = [r for r in sync if local_copy(out_dir, r).is_file()]
    if not have:
        return
    rc, out = remote_py(session, "import os\n" + "".join(f"print('CW_MISSING', {r!r}) if not os.path.exists({r!r}) else None\n" for r in have))
    for line in out.splitlines():
        if line.startswith("CW_MISSING "):
            r = line[len("CW_MISSING "):].strip()
            remote_py(session, f"import os\nos.makedirs(os.path.dirname({r!r}) or '.', exist_ok=True)\n")
            rc2, _ = colab(["upload", "-s", session, str(local_copy(out_dir, r)), r], timeout=900)
            log(f"  seeded {r} from the local copy (exit {rc2})")


def start(session: str, job: Path, job_args: list[str], uploads: list[str], sync: list[str], out_dir: Path) -> bool:
    remote_py(session, f"import os\nos.makedirs('{REMOTE}', exist_ok=True)\n")
    seed(session, sync, out_dir)
    for u in [str(job), *uploads]:
        rc, out = colab(["upload", "-s", session, u, f"/content/{Path(u).name}"], timeout=1800)
        if rc != 0:
            log(f"  upload {u} failed: {tail(out)}")
            return False
    import shlex
    cmd = " ".join(shlex.quote(x) for x in ["python3", "-u", f"/content/{job.name}", *job_args])
    wrapper = f"cd /content && {cmd} >> {REMOTE}/job.log 2>&1; echo $? > {REMOTE}/exitcode"
    code = (
        "import os, subprocess\n"
        f"d = '{REMOTE}'\n"
        "for f in ('exitcode', 'pid'):\n"
        "    p = os.path.join(d, f)\n"
        "    os.path.exists(p) and os.remove(p)\n"
        f"p = subprocess.Popen(['bash', '-c', {wrapper!r}], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "open(d + '/pid', 'w').write(str(p.pid))\n"
        "print('CW_STARTED', p.pid)\n"
    )
    rc, out = remote_py(session, code)
    ok = "CW_STARTED" in out
    log(f"  job {'started' if ok else 'NOT started'}: {tail(out, 2)}")
    return ok


def run_job(a) -> int:
    session, job = a.session, Path(a.then_run if getattr(a, "then_run", None) else a.job)
    job_args = list(getattr(a, "job_args", None) or [])
    out_dir = Path(a.out or f"colab_results/{session}")
    sync = [s for s in (a.sync or "").split(",") if s.strip()]
    uploads = [u for u in (a.upload or "").split(",") if u.strip()]
    poll = max(a.poll, 1) * MINUTE
    status_file = STATE / f"run-{session}.json"

    def set_status(state: str, extra: str = "") -> None:
        status_file.write_text(json.dumps({"state": state, "session": session, "job": str(job), "time": now(), "info": extra}, indent=1))

    if not job.is_file():
        log(f"job file not found: {job}")
        return JOB_FAILED
    if not session_alive(session):
        log(f"no live session '{session}'")
        set_status("NO_SESSION")
        return SESSION_LOST
    log(f"run {job} on session '{session}', sync={sync}, results -> {out_dir}")
    p = None
    for _ in range(3):
        p = probe(session)
        if p is not None:
            break
        time.sleep(20 * MINUTE / 60)
    restarts = 0
    if p and p.get("alive"):
        log("  job already running on the VM (monitor restarted)")
    elif p and p.get("exit") is not None:
        log(f"  job already finished on the VM (exit {p['exit']})")
    elif not start(session, job, job_args, uploads, sync, out_dir):
        set_status("FAILED_TO_START")
        return JOB_FAILED
    set_status("RUNNING")
    last_ok, result = time.time(), None
    while result is None:
        p = probe(session)
        if p is None:
            gone = (time.time() - last_ok) / MINUTE
            log(f"  VM not answering for {gone:.0f} min")
            if gone > a.lost_after:
                result = SESSION_LOST
            else:
                time.sleep(poll)
            continue
        last_ok = time.time()
        pull(session, sync, out_dir)
        if p.get("exit") is not None:
            result = OK if str(p["exit"]) == "0" else JOB_FAILED
            log(f"  job finished, exit code {p['exit']}")
        elif not p.get("alive"):
            if restarts < a.max_restarts:
                restarts += 1
                log(f"  job process gone without an exit code; restart {restarts}/{a.max_restarts}")
                start(session, job, job_args, uploads, sync, out_dir)
            else:
                result = JOB_STOPPED
        else:
            log("  running")
            set_status("RUNNING")
            time.sleep(poll)
    names = {OK: "DONE", JOB_FAILED: "FAILED", JOB_STOPPED: "STOPPED", SESSION_LOST: "LOST"}
    if result != SESSION_LOST:
        pull(session, sync, out_dir)
        if a.keep:
            log(f"  --keep: session '{session}' left running (it keeps using compute units; stop it with: colab stop -s {session})")
        else:
            rc, out = colab(["stop", "-s", session], timeout=300)
            log(f"  session stopped (exit {rc})")
            marker(session).unlink(missing_ok=True)
    else:
        m = marker(session)
        if m.exists():
            m.rename(m.with_suffix(f".lost-{int(time.time())}.json"))
    set_status(names[result])
    notify(f"Colab job {names[result]}", f"{job.name} on '{session}'. Results: {out_dir}", a.notify_cmd)
    return result


def cmd_run(a) -> int:
    a.then_run = None
    return run_job(a)


def cmd_status(a) -> int:
    STATE.mkdir(parents=True, exist_ok=True)
    for f in sorted(STATE.glob("grabbed-*.json")) + sorted(STATE.glob("run-*.json")):
        print(f"== {f.name}\n{f.read_text().strip()}")
    lf = STATE / "colab-wait.log"
    if lf.exists():
        print("== last log lines")
        print("\n".join(lf.read_text(encoding="utf-8").splitlines()[-a.lines:]))
    return OK


# ----------------------------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="colab-wait", description=__doc__.splitlines()[0])
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def grab_opts(p):
        p.add_argument("--gpus", default="A100", help="GPUs to try in order, comma-separated, e.g. A100,L4 (default A100)")
        p.add_argument("-s", "--session", default="cw", help="Colab CLI session name (default cw)")
        p.add_argument("--high-mem", action="store_true", help="ask for a high-RAM machine")
        p.add_argument("--window", help="only try inside these times, e.g. 06:00-11:00,14:00-20:00")
        p.add_argument("--tz", help="time zone of --window, e.g. Asia/Shanghai (default: this computer's)")
        p.add_argument("--now", action="store_true", help="ignore --window")
        p.add_argument("--then-run", metavar="JOB.py", help="after a GPU is acquired, run this script on it (see `run`)")
        run_opts(p, positional=False)

    def run_opts(p, positional=True):
        if positional:
            p.add_argument("job", help="local Python script to run on the VM")
            p.add_argument("-s", "--session", default="cw", help="session name (default cw)")
        p.add_argument("--args", dest="job_args", nargs=argparse.REMAINDER, help="arguments passed to the job script (must be last)")
        p.add_argument("--upload", help="extra local files to upload to /content, comma-separated")
        p.add_argument("--sync", help="remote paths to pull back every poll and put back on a new VM, comma-separated, "
                                      "e.g. /content/out/results.csv,/content/out/ckpt.pt")
        p.add_argument("--out", help="local folder for pulled files (default colab_results/<session>)")
        p.add_argument("--poll", type=int, default=5, help="minutes between checks while the job runs (default 5)")
        p.add_argument("--max-restarts", type=int, default=2, help="restarts if the job process vanishes (default 2)")
        p.add_argument("--lost-after", type=int, default=45, help="minutes without an answer before the VM counts as lost (default 45)")
        p.add_argument("--keep", action="store_true", help="do not stop the VM when the job ends")
        p.add_argument("--notify-cmd", help="shell command run on each event; gets COLAB_WAIT_TITLE / COLAB_WAIT_MESSAGE")

    p = sub.add_parser("grab", help="one attempt to get a GPU (for cron / Task Scheduler)")
    grab_opts(p)
    p.set_defaults(fn=cmd_grab)

    p = sub.add_parser("watch", help="keep trying every N minutes until a GPU is acquired (then optionally run a job)")
    grab_opts(p)
    p.add_argument("--every", type=int, default=15, help=f"minutes between attempts (default 15, lowest {MIN_EVERY})")
    p.add_argument("--max-hours", type=float, default=0, help="give up after this many hours (default: never)")
    p.add_argument("--regrab", type=int, default=0, help="if the VM is lost mid-job, wait for a new one up to N times (default 0)")
    p.set_defaults(fn=cmd_watch)

    p = sub.add_parser("run", help="run a script on an existing session, pull results, stop the VM at the end")
    run_opts(p)
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("status", help="show grabbed sessions, job states and the last log lines")
    p.add_argument("-n", "--lines", type=int, default=20)
    p.set_defaults(fn=cmd_status)

    a = ap.parse_args(argv)
    try:
        return a.fn(a)
    except KeyboardInterrupt:
        log("interrupted (the Colab VM, if any, keeps running: colab stop -s <session> to release it)")
        return 130


if __name__ == "__main__":
    sys.exit(main())
