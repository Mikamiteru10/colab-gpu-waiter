#!/usr/bin/env bash
# Offline scenario tests with a fake `colab` (tests/fake_colab.py). Minutes are shortened to seconds.
set -u
H=$(cd "$(dirname "$0")/.." && pwd); T=$(mktemp -d); PASS=0; FAIL=0
chmod +x "$H/tests/fake_colab.py"   # web uploads and some checkouts drop the executable bit
export COLAB_WAIT_COLAB_BIN="$H/tests/fake_colab.py" COLAB_WAIT_TEST_SECONDS=1 STEP_SECONDS=1 PYTHONPATH="$H"
CW(){ python3 -m colab_wait.cli "$@"; }
check(){ if [ "$1" = "$2" ]; then echo "PASS $3"; PASS=$((PASS+1)); else echo "FAIL $3 (got $1, want $2)"; FAIL=$((FAIL+1)); fi; }
fresh(){ export FAKE_ROOT=$T/$1 COLAB_WAIT_HOME=$T/$1/state; unset FAKE_FAIL_NEW FAKE_NEVER FAKE_LOSE_AFTER; cd $T; }

fresh a; FAKE_NEVER=A100,L4 CW grab --gpus A100,L4 >/dev/null; check $? 10 "grab: nothing available -> 10"
fresh b; FAKE_NEVER=A100 CW grab --gpus A100,L4 >/dev/null; check $? 0 "grab: falls back to L4 -> 0"
CW grab --gpus A100,L4 | grep -q "already holds"; check $? 0 "grab again: reuses the live session"
fresh c; CW grab --window 00:00-00:01 --tz Pacific/Kiritimati --gpus T4 >/dev/null; r=$?; [ $r = 11 ] || [ $r = 0 ]; check $? 0 "grab: window respected (11, or 0 if the minute matches)"
fresh d; mkdir -p $T/d/state; touch $T/d/state/cw.lock; CW grab --gpus T4 >/dev/null; check $? 12 "grab: lock held -> 12"
fresh e; FAKE_FAIL_NEW=3 CW watch --gpus T4 --every 1 >/dev/null; check $? 0 "watch: succeeds after 3 failures (interval floored to 5)"
grep -c "new --gpu T4" $T/e/state/colab-wait.log | grep -qx 4; check $? 0 "watch: 4 attempts logged"
fresh f; FAKE_NEVER=T4 CW watch --gpus T4 --every 5 --max-hours 0.004 >/dev/null; check $? 13 "watch: gives up after --max-hours"
fresh g; CW watch --gpus T4 --then-run $H/examples/train_example.py --sync /content/out/results.csv --poll 1 --args 3 >/dev/null
check $? 0 "watch+run: job completes -> 0"
[ "$(tail -n +2 $T/colab_results/cw/results.csv | wc -l)" = 3 ]; check $? 0 "run: results pulled (3 rows)"
python3 "$H/tests/fake_colab.py" status -s cw; check $? 1 "run: VM stopped at the end"
fresh h; printf 'import sys\nsys.exit(3)\n' > $T/bad.py; CW grab --gpus T4 >/dev/null; CW run $T/bad.py --poll 1 >/dev/null; check $? 1 "run: failing job -> 1"
fresh i; rm -rf $T/colab_results; FAKE_LOSE_AFTER=9 CW watch --gpus T4 --then-run $H/examples/train_example.py --sync /content/out/results.csv --poll 1 --lost-after 2 --regrab 1 --args 6 > $T/i.log 2>&1; r=$?
check $r 0 "watch+run: VM lost mid-job, re-grabbed, finished -> 0"
grep -q "seeded .*/content/out/results.csv" $T/i.log; check $? 0 "re-grab: earlier results put back on the new VM"
grep -q "^skip" $T/colab_results/cw/job.log; check $? 0 "re-grab: job skipped finished steps"
[ "$(tail -n +2 $T/colab_results/cw/results.csv | cut -d, -f1 | sort -n | uniq | wc -l)" = 6 ] && [ "$(tail -n +2 $T/colab_results/cw/results.csv | wc -l)" = 6 ]; check $? 0 "re-grab: 6 steps, none repeated"
CW status >/dev/null; check $? 0 "status runs"
echo "== $PASS passed, $FAIL failed"; [ $FAIL = 0 ]
