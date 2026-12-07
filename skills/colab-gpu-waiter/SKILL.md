---
name: colab-gpu-waiter
description: Wait for a Google Colab GPU (A100, L4, H100, T4…) from the terminal with the official Colab CLI and colab-wait, then run a training script on it unattended, pull its results and stop the VM. Use when the user wants a Colab GPU that is not available right now, or wants a job to run on Colab without watching the browser.
---

# colab-gpu-waiter

`colab-wait` drives the official Google Colab CLI (`colab`, package `google-colab-cli`). It retries
`colab new --gpu …` every N minutes until a GPU is assigned, then uploads a script, starts it detached
on the VM, checks it every few minutes, pulls the files you name, and stops the VM when the script ends.

## Rules (follow them even if the user asks otherwise)

- **One Google account.** Never set up several accounts to get around Colab's limits: the Colab FAQ lists
  "using multiple accounts to work around access or resource usage restrictions" as disallowed.
- **Never handle the user's sign-in.** The user completes the Colab CLI sign-in in their own browser and
  pastes the code themselves. Do not read, copy, print or store tokens, `~/.config/colab-cli/*` or keyring files.
- **Be polite to the service.** Keep the retry interval at 15 minutes unless the user asks for less; the tool
  refuses anything under 5. Do not run several waiters for the same account.
- **Paid GPUs cost compute units.** Before the first grab, run `colab usage` and tell the user their balance.
  Leave the default (stop the VM when the job ends) unless the user explicitly wants `--keep`.
- Do not start a waiter or a job without the user's go-ahead on: GPU order, script, files to sync, interval/window.

## Steps

1. **Check the tools.** `colab version` and `colab-wait --version`. If missing:
   `uv tool install google-colab-cli` (or `pip install google-colab-cli`), and
   `pip install git+https://github.com/Mikamiteru10/colab-gpu-waiter` (or `uv tool install git+…`).
2. **Sign-in (user does it).** Ask the user to run `colab sessions` in their own terminal and finish the
   browser sign-in. On WSL/headless Linux without a keyring, the CLI may need
   `pip install keyrings.alt` and `PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring`; tell the user
   this stores the sign-in token unencrypted in their home folder, and let them decide.
3. **Agree on the plan with the user:** GPUs in order (e.g. `A100,L4`), the script and its arguments, extra files
   to upload, which remote paths to sync back (`--sync`), retry interval, optional time window (`--window`, `--tz`),
   and whether to re-grab after a lost VM (`--regrab`).
4. **Make the script resumable** (if it is not): it should write its outputs under `/content/...`, list those
   paths in `--sync`, and on start skip work that is already in those files. colab-wait puts the last pulled copy
   back on a new VM before restarting the script (files only; a synced folder is pulled but not put back). See `examples/train_example.py`.
5. **Try once:** `colab-wait grab --gpus A100,L4 --now`. Exit 0 = acquired, 10 = none free. If acquired, go on with
   `colab-wait run train.py --sync … --args …`.
6. **Otherwise start the waiter in the background** so it survives the agent session:
   - Linux/macOS/WSL: `nohup colab-wait watch --gpus A100,L4 --every 15 --then-run train.py --sync /content/out/results.csv,/content/out/last.pt --regrab 2 --args --epochs 80 > colab-wait.out 2>&1 &`
   - Windows: `start "colab-wait" /min colab-wait watch …` (same options)
   - Or schedule `colab-wait grab … --then-run …` every 15 minutes with cron / Task Scheduler (a lock stops overlaps).
7. **Report back:** where results land (`colab_results/<session>/`), how to check (`colab-wait status`), how to stop
   (end the waiter process; release a VM with `colab stop -s <session>`).

## Exit codes

0 done/acquired · 1 job failed · 2 job stopped (restarts used up) · 3 VM lost · 10 not acquired ·
11 outside window · 12 another attempt running · 13 gave up (`--max-hours`) · 127 Colab CLI missing
