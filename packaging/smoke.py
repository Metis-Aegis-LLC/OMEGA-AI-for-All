"""Smoke-test a built app: it opens into the setup wizard, then Quit stops it and everything it started.
Usage: python packaging/smoke.py <command to start the app...>"""
import json, os, subprocess, sys, tempfile, time, urllib.request

tmp = tempfile.mkdtemp()
env = {**os.environ, "OMEGA_CONFIG": os.path.join(tmp, "config.yaml"), "OMEGA_DATA": os.path.join(tmp, "data"),
       "OMEGA_PORT": "8797"}
app = subprocess.Popen(sys.argv[1:] + ["--no-browser"], env=env)

def get(path, data=None, timeout=60):
    req = urllib.request.Request(f"http://127.0.0.1:8797{path}", data=data, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"{}")

ping = None
for _ in range(180):
    try:
        ping = get("/api/ping", timeout=5); break
    except Exception:
        if app.poll() is not None:
            sys.exit(f"the app exited early with {app.returncode}")
        time.sleep(1)
assert ping and ping["setup"] is True, ping
state = get("/api/setup")
print("machine:", state["machine"]["os_pretty"], state["machine"]["total_gib"], "GB")
st = get("/api/state")
assert st["launched"] is True, st
t = get("/api/train", timeout=120)
assert t["runners"] and t["example_data"], "the Training tab's scripts or example data are missing from the bundle"
print("training: found", t["hardware"]["kind"], "·", t["recommend"]["why"][:80])
print("opened into the wizard; quitting")
get("/api/quit", b"{}")
try:
    app.wait(timeout=90)
except subprocess.TimeoutExpired:
    app.kill(); sys.exit("the app didn't stop after Quit")
time.sleep(2)
try:
    get("/api/ping", timeout=5); sys.exit("OMEGA still answers after Quit")
except Exception:
    pass
print("stopped cleanly, exit", app.returncode)
