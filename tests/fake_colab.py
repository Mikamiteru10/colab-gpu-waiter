#!/usr/bin/env python3
"""A stand-in for the official `colab` CLI, for offline tests. The 'VM' is a local folder (FAKE_ROOT replaces /content).
FAKE_FAIL_NEW=N makes the first N `new` calls fail with 'Service Unavailable'. FAKE_LOSE_AFTER=K: the VM disappears after K execs."""
import json, os, shutil, subprocess, sys
root = os.environ["FAKE_ROOT"]; st_path = os.path.join(root, "_state.json")
os.makedirs(root, exist_ok=True)
st = json.load(open(st_path)) if os.path.exists(st_path) else {"new_calls": 0, "sessions": {}, "execs": 0}
def save(): json.dump(st, open(st_path, "w"))
import re
VM = os.path.join(root, "content")
m = lambda p: re.sub(r"(?<![\w/.-])/content", VM, p)   # map only a path that starts with /content (idempotent)
a = sys.argv[1:]; cmd = a[0]; s = a[a.index("-s") + 1] if "-s" in a else None
if cmd == "new":
    st["new_calls"] += 1; save()
    gpu = a[a.index("--gpu") + 1]
    if st["new_calls"] <= int(os.environ.get("FAKE_FAIL_NEW", "0")) or gpu in os.environ.get("FAKE_NEVER", "").split(","):
        print(f"ColabRequestError: {gpu}: Service Unavailable", file=sys.stderr); sys.exit(1)
    st["sessions"][s] = gpu; save(); os.makedirs(m("/content"), exist_ok=True); print(f"[colab] Session READY."); sys.exit(0)
if cmd == "status":
    sys.exit(0 if s in st["sessions"] else 1)
if cmd == "stop":
    st["sessions"].pop(s, None); save(); print("stopped"); sys.exit(0)
if s not in st["sessions"]:
    print("no such session", file=sys.stderr); sys.exit(1)
if cmd == "exec":
    st["execs"] += 1; save()
    if not st.get("lost") and st["execs"] > int(os.environ.get("FAKE_LOSE_AFTER", "1000000000")):
        # the VM disappears once, with everything on it (a new VM starts empty)
        pidf = m("/content/colab_wait/pid")
        if os.path.exists(pidf):
            subprocess.run(["pkill", "-KILL", "-g", open(pidf).read().strip()])   # the job dies with its VM
        st["sessions"].pop(s, None); st["lost"] = True; save(); shutil.rmtree(m("/content"), ignore_errors=True)
        print("connection lost", file=sys.stderr); sys.exit(1)
    code = m(sys.stdin.read())
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True); print(r.stdout, end=""); print(r.stderr, end="", file=sys.stderr); sys.exit(r.returncode)
if cmd == "upload":
    src, dst = a[-2], m(a[-1]); os.makedirs(os.path.dirname(dst), exist_ok=True)
    open(dst, "w").write(m(open(src).read())) if src.endswith(".py") else shutil.copy(src, dst); sys.exit(0)
if cmd == "download":
    src, dst = m(a[-2]), a[-1]
    if not os.path.exists(src): sys.exit(1)
    (shutil.copytree(src, dst, dirs_exist_ok=True) if os.path.isdir(src) else shutil.copy(src, dst)); sys.exit(0)
sys.exit(2)
