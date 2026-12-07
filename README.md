# colab-gpu-waiter

[中文说明](README_zh.md)

Stop refreshing the Colab page for a GPU. `colab-wait` asks for one from your terminal every N minutes
with Google's official [Colab CLI](https://github.com/googlecolab/google-colab-cli), and once it gets one it
runs your script on it unattended: it uploads the script, starts it detached on the VM, checks it every few
minutes, pulls back the files you name, and stops the VM when the script ends, so the VM does not keep using
compute units.

- `colab-wait watch --gpus A100,L4 --then-run train.py`: keep trying until an A100 (or else an L4) is free, then run.
- Works with a terminal AI agent (Claude Code, Codex, Gemini CLI, Antigravity…): give it the one-line prompt below.
- Standard library only; a single file (`colab_wait/cli.py`).
- If the VM is lost mid-run, it can wait for a new one and resume. Resuming relies on your script skipping
  finished work and on the result files it last pulled.

## Use it responsibly

- **One Google account per person.** The [Colab FAQ](https://research.google.com/colaboratory/faq.html) lists
  *"using multiple accounts to work around access or resource usage restrictions"* as disallowed on all runtimes.
  This tool has no multi-account feature, and adding one would break those terms.
- **Polite retries.** The default interval is 15 minutes and anything under 5 is refused. Run one waiter per account.
- **GPUs cost compute units.** Premium GPUs generally need a paid plan or compute units; check `colab usage`.
  The VM is stopped when your job ends unless you pass `--keep`.
- You are bound by Colab's Terms of Service. This project is not affiliated with or endorsed by Google.

## Requirements

- Python ≥ 3.9 on Linux, macOS or Windows (WSL2 tested).
- The official Colab CLI on your `PATH`, signed in once:
  ```bash
  uv tool install google-colab-cli      # or: pip install google-colab-cli
  colab sessions                        # first run: sign in in your browser, paste the code back
  colab usage                           # your compute-unit balance
  ```
  On WSL or a headless Linux box without a keyring the CLI may need `pip install keyrings.alt` and
  `export PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring`. That stores your sign-in token
  **unencrypted** in your home folder, so use it only on a machine you control.

## Install

```bash
pip install git+https://github.com/Mikamiteru10/colab-gpu-waiter
# or: uv tool install git+https://github.com/Mikamiteru10/colab-gpu-waiter
colab-wait --help
```

## One-line prompt for an AI agent

Paste this into Claude Code, Codex or any terminal agent, edited to your case:

> Read https://github.com/Mikamiteru10/colab-gpu-waiter/blob/main/skills/colab-gpu-waiter/SKILL.md and follow it: install colab-gpu-waiter, let me sign in to the Colab CLI myself, then wait for an A100 (fall back to L4), run `train.py --epochs 80` on it, sync `/content/out/results.csv` back every 5 minutes, and stop the VM when it finishes.

The agent sets everything up and starts the waiter in the background. You only do the browser sign-in.
To install the skill permanently in Claude Code, copy `skills/colab-gpu-waiter/` into `~/.claude/skills/`.

## Use it yourself

```bash
# one attempt right now (exit 0 = got one, 10 = none free)
colab-wait grab --gpus A100,L4 --now

# keep trying every 15 min; when a GPU is assigned, run train.py on it
colab-wait watch --gpus A100,L4 --every 15 \
  --then-run train.py --upload data_prep.py --sync /content/out/results.csv,/content/out/last.pt \
  --regrab 2 --args --epochs 80

# only try at certain times of day (e.g. off-peak), in a given time zone
colab-wait watch --gpus A100 --window 06:00-11:00,14:00-20:00 --tz Asia/Shanghai --then-run train.py

# run on a session you already have
colab-wait run train.py -s cw --sync /content/out/results.csv

colab-wait status        # grabbed sessions, job state, last log lines (log: ~/.colab-wait/colab-wait.log)
```

To keep `watch` running after you close the terminal, use `nohup colab-wait watch … > colab-wait.out 2>&1 &`
(Linux, macOS or WSL) or `start "colab-wait" /min colab-wait watch …` (Windows). Another way is to schedule
`colab-wait grab … --then-run …` every 15 minutes with cron or Task Scheduler; a lock file stops two attempts
from overlapping.

Results go to `colab_results/<session>/` (`--out` to change it), together with the script's `job.log`.
You get a desktop notification (Windows, WSL, macOS or Linux `notify-send`) when a GPU is acquired and when
the job ends. `--notify-cmd` runs your own command with `$COLAB_WAIT_TITLE` and `$COLAB_WAIT_MESSAGE`, for
example to send a phone push.

## What your script should do

- Write its outputs under `/content/…` and pass those paths to `--sync`. They are pulled every `--poll` minutes (default 5).
- **To survive a lost VM**, skip work that is already in those files when it starts. On a new VM, colab-wait puts
  the last pulled copy of each synced *file* back before restarting the script. Folders are pulled but not put back.
  See [`examples/train_example.py`](examples/train_example.py).
- An exit code of 0 counts as success. Anything else is reported as failed.

## How it works

| step | what colab-wait does with the official CLI |
|---|---|
| wait | `colab new -s <session> --gpu <G>` for each GPU in order, one request each (`COLAB_CLI_ASSIGN_RETRIES=0`), every `--every` minutes |
| start | `colab upload` the script and extra files to `/content`; `colab exec` starts it with `nohup` in its own process group, writing `job.log`, `pid` and `exitcode` under `/content/colab_wait/` |
| check | every `--poll` minutes, a small `colab exec` reads `pid` and `exitcode`; `colab download` fetches `job.log` and the `--sync` paths |
| end | exit code found → final pull → `colab stop`. Process gone without an exit code → restart (`--max-restarts`, default 2). No answer for `--lost-after` minutes (default 45) → VM counted as lost; with `--regrab N` it waits for a new one |

Exit codes: 0 done/acquired · 1 job failed · 2 job stopped · 3 VM lost · 10 not acquired · 11 outside window ·
12 another attempt running · 13 gave up · 127 Colab CLI missing.

## Status and testing

This tool grew out of shell scripts that ran a research queue on Colab A100/L4 runtimes from WSL2 (Windows 11,
`google-colab-cli` 0.8.0) for several weeks in late 2026. This Python version is a clean rewrite of those scripts. So far the rewrite has been tested only against a fake CLI:
`bash tests/run_tests.sh` runs 17 offline scenario tests against a fake CLI (`tests/fake_colab.py`), covering
GPU fallback, time windows, locking, give-up, job success and failure, VM stop, and a VM lost mid-job followed by
re-grab and resume. No Google account is needed for them. Issues and pull requests are welcome, especially
reports from macOS and native Windows.

## License

MIT
