# Asurada Windows 原生移植与验收方案

2026-12-08。实施方案，待开发与 Windows 实机验收。基线采用当前工作树，包含机械头伴随进程和固件的本地改动。开始实施时记录对应提交和未提交文件，保证 Windows 与 Mac 测的是同一版本。

本分支提供方案、Mac 的日语语音参考实现、机械头配套源码和最小日语音色包。Windows 专属适配按下文实现。

## 交付范围

工程交接使用 [完整移植交接清单](Asurada_Windows完整移植交接清单.md)，其中列出这条分支已有的源码、日语素材、各模型的用途和取得方式。

在运行 F1 25 的 Windows 10 或 11 x64 电脑上，用原生 PowerShell 和 CPython 3.11 安装、启动和退出 Asurada。干净检出应能完成回放、接收本机 UDP、计算策略并显示仓库自带的网页仪表。语音也纳入同一移植版本。以 Windows 系统语音和可选的语音后端验收，可使用仓库提供的日语适配器与参考音频，也可在本机配置其他音色。缺少音色包时仍可使用核心、网页和系统语音。

网页仪表与完整 G.S.X 座舱的静态资源均随仓库提供。ESP 机械头是设备级验收，使用已配对设备完成。初代 AC 的遥测接入沿用其单独方案，在 Windows 核心可运行后接入。[G.S.X 文件入口](../../live-dashboard/gsx/index.html) · 初代 AC 调研另有本地专题

## Windows 端适配清单

按 A 至 D 实施。A 使干净检出可运行，B 恢复 Windows 电脑上的语音，C 恢复网页里的共享问答，D 验收附加设备和用户自备音色。每项都从原入口验收。

### A. 启动、文件和回放

| 仓库入口 | 当前平台依赖 | Windows 实现与通过条件 |
|---|---|---|
| CLI 和普通仪表导入 | `__main__` → `app` → `speech_client` → `speech_service`，启动即导入 `fcntl`。仪表服务也导入同一客户端。 | 把 `read_message` 和 `write_message` 移到纯 Python 模块。按需加载平台服务实现。普通 Windows 环境能运行 `--help`、`--demo`、`--capture-jsonl`，并能启动 `live-dashboard/server.py`。[CLI](../../asurada-core/src/asurada/__main__.py) · [客户端](../../asurada-core/src/asurada/speech_client.py#L12) · [消息编解码](../../asurada-core/src/asurada/speech_service.py) · [仪表](../../live-dashboard/server.py#L28) |
| 实时 UDP 启动和收尾 | `--live-udp` 固定启动共享语音，默认地址依赖 `/tmp`、`os.getuid()` 和 Unix 权限。 | Windows 先在进程内使用 `ConsoleVoiceOutput` 和原有 `SpeechOutputDriver`，无声模式也能完整运行。F1 25 同机发到 UDP 20778 时能持续更新仪表。Ctrl+C 后日志落盘、接收线程退出、端口可立即重开。[实时分支](../../asurada-core/src/asurada/__main__.py) · [语音调度时钟](../../asurada-core/src/asurada/speech_driver.py) · [实时收尾](../../asurada-core/src/asurada/app.py#L135) |
| 运行目录和快照 | 安装后默认路径按 POSIX 布局，快照读取依赖 `os.O_NONBLOCK`。仪表持续读文件时可能与 Windows 的原子替换冲突。 | 安装后默认使用 `%LOCALAPPDATA%\Asurada`，沿用 `ASURADA_RUNTIME_DIR` 覆盖。按平台打开文件，保留类型、大小、会话和新鲜度校验。处理短暂共享冲突，仪表打开时持续写快照，且读取端始终拿到完整 JSON。用含空格和中文的目录实测。[路径](../../asurada-core/src/asurada/paths.py) · [快照读取](../../asurada-core/src/asurada/published_session.py) · [原子发布](../../asurada-core/src/asurada/live_dashboard_feed.py#L43) |
| 复盘和语音缓存文件锁 | 复盘任务、采集投影缓存、语音渲染缓存均使用 `fcntl.flock`。 | 用 Windows 文件锁实现原有锁语义，按调用点保留等待或立即失败行为。两进程并发时仅一个重建同一缓存，进程异常退出后可重试，读者只看到完整结果。[复盘任务](../../asurada-core/src/asurada/workflow_store.py#L59) · [投影缓存](../../asurada-core/src/asurada/review_capture.py#L120) · [语音缓存](../../asurada-core/src/asurada/race_voice_render.py) |
| 安装与持续验证 | 仓库构建已定义核心依赖，现有 CI 只有 Ubuntu 和 macOS。部分本地启动脚本使用 `.venv/bin/python`。 | 加入 Windows x64 / Python 3.11 测试任务和 PowerShell 启动说明。用 `Scripts\python.exe`，子进程协议和文本读写固定 UTF-8。基础 CI 跑安装、CLI、demo、抓包、仪表和 UDP。ASR、TTS 和 ESP 依赖按实际功能安装。[依赖分组](../../asurada-core/pyproject.toml) · [CI](../../.github/workflows/regressions.yml) |

### B. Windows 本机语音

| 仓库入口 | 当前平台依赖 | Windows 实现与通过条件 |
|---|---|---|
| 系统 TTS 和 WAV 播放 | 后端默认选 macOS `say` 或 Linux Piper，赛事 WAV 播放默认找 `afplay` 或 `aplay`。 | 实现 Windows 系统 TTS 和可取消的 WAV 播放，先用已安装的系统语言音色加默认音频设备。无专用音色也能播放一条由实况触发的播报。验收插播、取消、播放结束回执以及音频设备不可用时的诊断。[后端选择](../../asurada-core/src/asurada/tts_backends.py) · `asurada-core/src/asurada/race_voice.py` |
| Windows 电脑的麦克风和 ASR | Apple Speech 及一部分本地、云端 ASR 入口直接调用 macOS 采集层。 | 接 Windows 麦克风采集，向已有 ASR 后端交付标准 PCM 或 WAV。Windows 电脑录音与 ESP 文件输入共用识别层。验证中文问题、短暂停顿、无输入、取消和下一轮恢复。[采集实现](../../asurada-core/src/asurada/macos_audio_capture.py) · [文件 ASR](../../asurada-core/src/asurada/open_asr.py#L74) · [语音侧车 ASR](../../asurada-core/src/asurada/voice_sidecar_asr.py) |
| Python 子进程 I/O 和取消 | POSIX 执行器用 selector 轮询管道，由 `killpg` 停止子进程组。命令式 LLM 解释、分析和部分音频后端共用它。 | Windows 分支用线程或异步 I/O 读写管道，统一超时、取消、退出与子进程回收，保留输出大小限制。用中文输入跑一条命令，并在命令仍运行时取消，验证回收后可立即重试。[执行器](../../asurada-core/src/asurada/capture_process.py#L10) · [LLM 调用](../../asurada-core/src/asurada/llm_explainer.py) |

### C. 网页问答和共享电台

| 仓库入口 | 当前平台依赖 | Windows 实现与通过条件 |
|---|---|---|
| 多进程共享语音 | 使用 Unix Socket、文件锁、UID 和文件权限管理服务。 | Windows 用限本机当前用户访问的命名管道，沿用消息字段和调度语义。核心、网页和问答共用一个队列，保留单实例、健康检查、旧请求失效、请求超时和停止回执。重复启动客户端、切换会话和强制退出后都可恢复。[服务端](../../asurada-core/src/asurada/speech_service.py) · [进程管理](../../asurada-core/src/asurada/live_speech.py) |
| 完整 G.S.X 网页问答与耳机 | 问答按钮调用 `/usr/bin/open` 启动 AppKit 应用，耳机流靠 Unix 文件描述符传递。 | Windows 直接启动跨平台问答进程，控制和 PCM 用明确的数据通道交付给同一电台。验证在网页启动问答、实际耳机出声、关闭网页后停止以及高优先级赛事消息插播。已有 G.S.X 静态目录可直接用于此轮验收。`live-dashboard/qa_session.py` · `asurada-core/src/asurada/cockpit_audio.py` |

### D. ESP 机械头和自备音色

| 仓库入口 | 当前平台依赖 | Windows 实现与通过条件 |
|---|---|---|
| ESP 伴随进程、发现和配对 | 启动脚本使用 Bash、`/dev/cu.usbmodem*`、macOS 的 PlatformIO 路径和 Apple Speech 构建。配网对话框使用 AppleScript，Node 侧默认 Python 路径为 `.venv/bin/python`。 | 提供 PowerShell 入口，显式指定 Python、Chromium 和 ESP IP，使用 COM 串口与原有配对协议。配对密钥在本机生成或由用户单独迁入。先试 IP 直连，再测局域网发现与 USB 配对。验证头部画面、录音、播放回执与中文同显。`esp32-display/head-local.sh` · `esp32-display/pair_head.py` · [配网](../../esp32-display/provision.py) · `esp32-display/head-voice.mjs` |
| ESP 录音识别与回复合成 | `hear` 调用 Apple Speech，`speak` 调用 MLX 合成并用符号链接装配临时包。 | 把 ESP 上传的 WAV 交给 B 项的文件识别，再用 Windows TTS 后端生成 PCM 供 ESP 播放。由播放回执驱动字幕和下一轮收音，测断句到第一声。涉及 Windows 上的文件复制时使用普通文件或可配置路径。`esp32-display/head_voice.py` · `esp32-display/head-voice.mjs` |
| 自备日语音色 | 现有合成读 MLX 底模、原适配器和参考音频。查询渲染器从音色包中读取解释器绝对路径。 | 这项仅在用户选用专用音色时启用。Windows 选可配置的合成后端，加载本机包，使用同规格底模、适配器、说话人向量和参考音频。验证同音色的新句、带数字的短报位和缓存命中。系统语音轮次可以独立验收。[音色加载](../../asurada-core/src/asurada/race_voice_render.py) · `asurada-core/src/asurada/query_voice_player.py` |

F1 UDP 源、F1 解码组帧、策略规则、状态快照协议、浏览器仪表和 ESP 的录音与播放协议均沿用现有实现。Windows 主要适配宿主的进程、文件、音频和设备连接。ESP 当前独立对话模式通过 D 项验收，接收并播报实时赛况还需把赛况事件接进这条设备通路。[UDP 输入](../../asurada-core/src/asurada/udp_ingest.py) · [F1 实时管线](../../asurada-core/src/asurada/runtime_pipeline.py) · [ESP 模式说明](../../esp32-display/README.md)

音色资源通过环境变量或本机配置选取。现有 `ASURADA_RACE_VOICE_PACK` 可指定赛事包，`ASURADA_HEAD_VOICE_DIR` 可指定机械头音色目录。显式选定的后端或音色无效时，启动日志须指出原因，仪表和遥测仍可用。用户可在系统语音和无声模式之间切换。安装说明写清后端、语言、依赖和如何检查实际生效的设置。

## Windows 上怎么试

以下是 A 项落地后的测试命令。当前工作树缺少 Windows 适配，启动时会遇到 `fcntl` 导入链问题。首次测试用临时运行目录，因为启动不同模式可能重置会话日志。

从仓库根目录打开 PowerShell 安装并测试回放。使用虚拟环境的解释器可直接执行这些命令。

```powershell
py -3.11 -m venv .venv-win
$asuradaPython = (Resolve-Path .\.venv-win\Scripts\python.exe).Path
& $asuradaPython -m pip install -e '.\asurada-core[dashboard]'
$env:ASURADA_RUNTIME_DIR = Join-Path ([System.IO.Path]::GetTempPath()) ('asurada-smoke-' + [guid]::NewGuid().ToString('N'))
$env:ASURADA_TTS_BACKEND = 'null'
$env:PYTHONUTF8 = '1'

& $asuradaPython -m asurada --help
& $asuradaPython -m asurada --demo
& $asuradaPython -m asurada --capture-jsonl .\asurada-core\data\capture_samples\f1_25_udp_frame_fixture.jsonl
& $asuradaPython -m asurada --build-dashboard
Get-Item (Join-Path $env:ASURADA_RUNTIME_DIR 'dashboard\debug_dashboard.html')
```

检查回放日志显示 1 帧标准化快照，赛道为上海。接着在同一个终端启动实时接收。在 F1 25 开启 UDP 遥测，目标设为 `127.0.0.1`、端口 `20778`，格式选 F1 25。进入赛道后检查车速和挡位变化。

```powershell
& $asuradaPython -m asurada --live-udp --udp-host 127.0.0.1 --udp-port 20778
```

在另一个 PowerShell 从同一个仓库根目录启动仪表。把 `$asuradaRuntime` 设为第一个终端中 `$env:ASURADA_RUNTIME_DIR` 的实际值。浏览器打开 `http://127.0.0.1:8766/`。

```powershell
$asuradaPython = (Resolve-Path .\.venv-win\Scripts\python.exe).Path
$asuradaRuntime = Read-Host '输入第一个窗口使用的 ASURADA_RUNTIME_DIR'
& $asuradaPython .\live-dashboard\server.py --feed-path (Join-Path $asuradaRuntime 'dashboard\live_payload.json')
```

要看完整 G.S.X 座舱，在第二个终端启动下列服务。它默认从仓库加载 `live-dashboard/gsx/`，浏览器打开 `http://127.0.0.1:8767/`。

```powershell
& $asuradaPython .\live-dashboard\cockpit_server.py (Join-Path $asuradaRuntime 'dashboard\live_payload.json') --port 8767
```

## 通过条件

| 场景 | 你在 Windows 上能看到或听到的结果 |
|---|---|
| 干净检出，无独立音色包 | 安装成功，CLI 帮助、demo 和仓库内 F1 25 抓包回放都可运行。安装目录带空格或中文时也能运行。 |
| 与 F1 25 在同一台电脑 | 仪表实时显示车速、挡位和圈次。暂停、退赛及重开之后，仪表识别断流并切换到新场次。日志可复盘。Ctrl+C 后可立即用同一端口重启。 |
| 系统语音和问答 | 完成一次实时主动播报和一次赛况问答。取消在播的句子，旧句子随后没有补播。切换至新会话后，回答使用新会话的数据。 |
| 可选 ESP 联调 | 机械头能收音、识别、回答并显示中文字幕。字幕时间对齐设备实际发声。记录从设备断句到第一声的耗时，以及取消后实际停声的时间。 |
| 可选日语音色 | 用同一套文本生成报告位置、带数字的车距和自由回答。与 Mac 的听感基准对照，核对音色、读音和数字，并在游戏运行时测首声延迟。 |

在现有 CI 的 Ubuntu 和 macOS 之外加入 Windows x64，覆盖安装、CLI、demo、抓包回放、仪表文件和本机 UDP。语音测试用替代播放器验证调度和取消，系统声音、音色相似度以及 ESP 播放用你的 Windows 和实体设备验收。留存提交号、Python 版本、所选音频后端、失败命令和输出，便于复现。[现有 CI](../../.github/workflows/regressions.yml)
