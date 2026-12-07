"""Example job: resumable, writes its results to /content/out/results.csv (pass --sync /content/out/results.csv).
On a new VM colab-wait puts the last pulled results.csv back first, so finished rows are skipped."""
import csv, os, sys, time
out = "/content/out/results.csv"
os.makedirs(os.path.dirname(out), exist_ok=True)
done = set()
if os.path.exists(out):
    done = {row["step"] for row in csv.DictReader(open(out))}
steps = int(sys.argv[1]) if len(sys.argv) > 1 else 3
for i in range(steps):
    if str(i) in done:
        print("skip", i); continue
    time.sleep(float(os.environ.get("STEP_SECONDS", "60")))   # stand-in for real training
    new = not os.path.exists(out)
    with open(out, "a", newline="") as f:
        w = csv.writer(f)
        if new: w.writerow(["step", "value"])
        w.writerow([i, i * i])
    print("done", i, flush=True)
