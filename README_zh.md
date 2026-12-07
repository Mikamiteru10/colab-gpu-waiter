# colab-gpu-waiter

[English](README.md)

不用再守着 Colab 网页抢卡。`colab-wait` 通过 Google 官方的 [Colab CLI](https://github.com/googlecolab/google-colab-cli)，在终端里每隔 N 分钟申请一次 GPU。一旦申请到，它会无人值守地把你的脚本跑完：上传脚本，在虚拟机上后台启动，每隔几分钟检查一次，把你指定的结果文件拉回本地。脚本结束后自动停掉虚拟机，不再继续消耗计算单元。

- `colab-wait watch --gpus A100,L4 --then-run train.py`：一直尝试，直到申请到 A100（没有就退而用 L4），然后开跑。
- 可以交给终端里的 AI 助手（Claude Code、Codex、Gemini CLI、Antigravity 等）：把下面那句提示词发给它即可。
- 只用 Python 标准库，代码在一个文件里（`colab_wait/cli.py`）。
- 跑到一半虚拟机丢了，可以重新等卡并接着跑。前提是你的脚本会跳过已完成的部分，并且它依靠的是最后一次拉回本地的结果文件。

## 请合规使用

- **每人只用一个 Google 账号。** [Colab 常见问题](https://research.google.com/colaboratory/faq.html)把“使用多个账号来规避访问或资源用量限制”列为所有运行时都禁止的行为。本工具不提供多账号功能，也请不要自行添加。
- **不要频繁请求。** 默认每 15 分钟申请一次，低于 5 分钟的间隔会被拒绝。一个账号只运行一个等待进程。
- **GPU 会消耗计算单元。** 高端 GPU 一般需要付费套餐或计算单元，可以用 `colab usage` 查看余额。除非加 `--keep`，任务结束后虚拟机会自动停掉。
- 使用时须遵守 Colab 服务条款。本项目与 Google 无关，也未获其认可。

## 环境要求

- Python ≥ 3.9。可在 Linux、macOS、Windows 上运行，已在 WSL2 上测试。
- 官方 Colab CLI 在 `PATH` 里，并且已经登录过一次：
  ```bash
  uv tool install google-colab-cli      # 或者 pip install google-colab-cli
  colab sessions                        # 第一次运行时会让你在浏览器里登录，把授权码粘贴回来
  colab usage                           # 查看计算单元余额
  ```
  在 WSL 或没有图形界面的 Linux 上，如果没有系统密钥环，CLI 可能需要先 `pip install keyrings.alt`，再 `export PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring`。这样登录凭据会**以明文**保存在你的主目录里，请只在你自己掌控的电脑上这样做。

## 安装

```bash
pip install git+https://github.com/Mikamiteru10/colab-gpu-waiter
# 或者 uv tool install git+https://github.com/Mikamiteru10/colab-gpu-waiter
colab-wait --help
```

## 一句话交给 AI 助手

把下面这句改成你的情况，发给 Claude Code、Codex 或其他终端 AI 助手：

> 阅读 https://github.com/Mikamiteru10/colab-gpu-waiter/blob/main/skills/colab-gpu-waiter/SKILL.md 并照做：安装 colab-gpu-waiter，让我自己登录 Colab CLI，然后等一块 A100（没有就用 L4），在上面运行 `train.py --epochs 80`，每 5 分钟把 `/content/out/results.csv` 同步回来，跑完后停掉虚拟机。

助手会把一切配好，并在后台启动等卡进程。你只需要在浏览器里完成登录。想在 Claude Code 里长期使用这个技能，可以把 `skills/colab-gpu-waiter/` 复制到 `~/.claude/skills/`。

## 自己使用

```bash
# 立即尝试一次（退出码 0 = 申请到，10 = 暂时没有空闲）
colab-wait grab --gpus A100,L4 --now

# 每 15 分钟尝试一次；申请到 GPU 后在上面运行 train.py
colab-wait watch --gpus A100,L4 --every 15 \
  --then-run train.py --upload data_prep.py --sync /content/out/results.csv,/content/out/last.pt \
  --regrab 2 --args --epochs 80

# 只在每天的某些时段尝试（比如闲时），时段按指定时区计算
colab-wait watch --gpus A100 --window 06:00-11:00,14:00-20:00 --tz Asia/Shanghai --then-run train.py

# 在已有的会话上运行
colab-wait run train.py -s cw --sync /content/out/results.csv

colab-wait status        # 查看已申请的会话、任务状态和最近的日志（日志在 ~/.colab-wait/colab-wait.log）
```

想让 `watch` 在关掉终端后继续运行，可以这样启动：
- Linux、macOS 或 WSL：`nohup colab-wait watch … > colab-wait.out 2>&1 &`
- Windows：`start "colab-wait" /min colab-wait watch …`

也可以用 cron 或 Windows 任务计划程序，每 15 分钟运行一次 `colab-wait grab … --then-run …`。程序有锁文件，两次尝试不会重叠。

结果和脚本的 `job.log` 一起保存在 `colab_results/<会话名>/`，可以用 `--out` 修改位置。申请到 GPU 和任务结束时，会弹出桌面通知（支持 Windows、WSL、macOS，以及 Linux 的 `notify-send`）。用 `--notify-cmd` 可以运行你自己的命令，它能读到 `$COLAB_WAIT_TITLE` 和 `$COLAB_WAIT_MESSAGE` 两个变量，比如用来推送到手机。

## 你的脚本需要满足的条件

- 输出写在 `/content/…` 下，并把这些路径传给 `--sync`。它们每隔 `--poll` 分钟（默认 5）拉回本地一次。
- **如果想在虚拟机丢失后接着跑**，脚本启动时要跳过结果文件里已经完成的部分。换到新虚拟机后，colab-wait 会先把每个同步过的**文件**最后拉回的那份放回去，再重启脚本。文件夹只会拉回本地，不会放回去。示例见 [`examples/train_example.py`](examples/train_example.py)。
- 退出码为 0 视为成功，其他退出码都报告为失败。

## 工作原理

| 阶段 | colab-wait 调用官方 CLI 做什么 |
|---|---|
| 等卡 | 每隔 `--every` 分钟，按顺序对每种 GPU 执行一次 `colab new -s <会话> --gpu <G>`（每次只请求一次，`COLAB_CLI_ASSIGN_RETRIES=0`） |
| 启动 | 用 `colab upload` 把脚本和附加文件传到 `/content`；用 `colab exec` 以 `nohup` 在独立进程组里启动脚本，在 `/content/colab_wait/` 下写 `job.log`、`pid` 和 `exitcode` |
| 检查 | 每隔 `--poll` 分钟，用一次很小的 `colab exec` 读取 `pid` 和 `exitcode`，再用 `colab download` 拉回 `job.log` 和 `--sync` 指定的路径 |
| 结束 | 读到退出码：最后拉取一次，然后 `colab stop`。<br>进程消失但没有退出码：重启脚本，最多 `--max-restarts` 次（默认 2）。<br>超过 `--lost-after` 分钟（默认 45）没有响应：视为虚拟机已丢失；如果设了 `--regrab N`，会重新等卡，最多 N 次 |

退出码：

| 退出码 | 含义 |
|---|---|
| 0 | 完成，或已申请到 GPU |
| 1 | 任务失败 |
| 2 | 任务停止（重启次数用完） |
| 3 | 虚拟机丢失 |
| 10 | 没有申请到 |
| 11 | 不在允许的时段内 |
| 12 | 已有另一次尝试在进行 |
| 13 | 超时放弃（`--max-hours`） |
| 127 | 找不到 Colab CLI |

## 现状与测试

这个工具源自一套 shell 脚本。2026 年底，这套脚本在 WSL2（Windows 11，`google-colab-cli` 0.8.0）上用 Colab 的 A100 / L4 跑了几周科研任务队列。现在的 Python 版本是对那套脚本的重写，目前只在模拟 CLI 上测试过：运行 `bash tests/run_tests.sh` 会用 `tests/fake_colab.py` 跑 17 个离线场景，不需要 Google 账号。覆盖的场景有：
- GPU 依次回退、时段限制、锁文件、超时放弃；
- 任务成功、任务失败、结束后停掉虚拟机；
- 跑到一半虚拟机丢失，然后重新等卡、接着跑。

欢迎提 issue 和 PR，尤其欢迎 macOS 和原生 Windows 上的使用反馈。

## 许可证

MIT
