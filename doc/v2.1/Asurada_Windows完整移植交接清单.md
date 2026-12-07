# Asurada Windows 完整移植交接清单

2026-12-08。和 [Windows 原生移植与验收方案](Asurada_Windows原生移植与验收方案.md) 配套。完整移植以当前 Mac 上的 F1 25 赛事搭档、网页问答和 ESP 日语对话为基准。另列基础版所需资源，方便先在 Windows 跑通。初代 AC 数据接入仍按其自己的协议和计划实施。

## 先检查 Windows 手里的源码版本

第一版交接分支 `codex/windows-port-plan` 的提交 `1869d4c` 以公开开发分支 `ea40653` 为基础，后续在此分支补充文档。它能交付移植方案与公开开发基线。下表列出复现当前 Mac 功能所需的额外开发版本。

| 功能 | 交接分支已有 | 与 Mac 当前版本对齐还需要 |
|---|---|---|
| F1 25 遥测、状态、策略与普通网页仪表 | 核心、回放样本、赛道 profile、规则、`live-dashboard/static/` 和 UDP 入口都在 Git。 | 实现方案 A 项的 Windows 启动与文件适配。若要以当前 Mac 功能为基准，源码基线以本地 `eec5101` 为起点。 |
| 比赛中的日语报位、预录播放和动态查询 | 交接分支已有 `voice_assets/radio.tsv`、`build_race_voice_pack.py` 以及较早的 `race_voice_catalog.py`、`race_voice_render.py`。 | Mac 的 `9dc0ca5`、`083e1dd`、`eec5101` 三个本地提交包含更新的日语播报和测试。以 `eec5101` 为基准可取得 `race_voice.py`、`race_voice_player.py`、`query_voice_player.py`、`race_translation.py`、更新后的渲染器和小量随代码保存的音频。交接分支的远端提交还没包含这三笔。 |
| 完整 G.S.X 网页问答 | 仓库自带的是普通仪表资产。 | 当前完整座舱后端和问答绑定在 Mac 开发基线。另需复制完整的 G.S.X 静态目录。 |
| ESP 机械头独立日语对话 | Git 上已有较早的显示与音频伴随进程。 | Mac 工作树里的 `esp32-display/head-voice.mjs`、`head_voice.py`、`head-pairing.mjs`、`discovery.mjs`、`pair_head.py`、`head-local.sh` 尚未纳入当前提交。还要带同版本的 `stream.mjs`、固件协议与麦克风代码改动，以及机械头调用的座舱术语和人名解析源码。核对工作树版本后交接，避免只复制入口脚本。 |

纯 Windows 开发先在上述源码版本中实现宿主适配。适配人员应记录正在构建的 Git 提交和附加源码快照版本。设备链路配套文件可用源代码归档单独交接。公共分支用于审阅和拉取代码，专用音色、配对文件和个人数据通过用户控制的渠道交接。

## 模型分别做什么，Windows 去哪里拿

| 模型或引擎 | 当前用途和配置 | 哪一步需要，如何取得 |
|---|---|---|
| **规则策略与赛道数据** | 仓库中的 F1 25 赛道语义、策略和数据合同。 | 基础版必需，随源码检出。接遥测、算策略、显示仪表和跑回放可以在无模型环境先验收。 |
| **LightGBM 策略模型** | 追击、防守、压力、事件影响和策略等辅助候选。远端基线核实有 10 个 `*_model_baseline.txt` 权重文件，24 个引用权重的报告均带资产清单。同一权重可被多个报告引用。 | 基础版可选。对齐 Mac 的模型辅助模式时，从仓库取完整的 `asurada-core/training/reports/` 对应模型与报告，用 `.[models]` 安装运行依赖，保留目录结构。启动核对实际模型就绪，并检查资产散列、特征架构与准入状态。[模型加载与核验](../../asurada-core/src/asurada/model_assets.py) · [依赖清单](../../asurada-core/pyproject.toml) |
| **Ollama `qwen3:8b`** | 现有 ESP 自由对话和 G.S.X 问答使用它生成回答。选用 Ollama 的策略解释与人格 LLM 也可用它。ESP 当前要求输出日文台词加中文译文。 | 要复现现有自由问答时安装 Windows Ollama，然后 `ollama pull qwen3:8b`。Mac 查到当前缓存约 5.2 GB，模型标签随发布可能更新。Windows 先验证本机 11434 API。[Windows 安装](https://docs.ollama.com/windows) · [Qwen3 标签](https://ollama.com/library/qwen3) |
| **Ollama `qwen3:4b`** | 当前实现中用于可选的赛中自由问句理解和日语动态翻译。`ASURADA_RACE_TRANSLATION_MODEL` 可覆盖翻译模型。ESP 自由对话的 8B 已同时生成两种语言。 | 启用这些独立的实时赛事问答路径时，用 `ollama pull qwen3:4b`。Mac 查到当前缓存约 2.5 GB。固定播报文本和单独的 ESP 8B 对话不依赖它。[模型标签](https://ollama.com/library/qwen3) |
| **中文语音识别 ASR** | Mac 机械头和 G.S.X 的主要识别走 Apple Speech。仓库已有 Faster-Whisper 的文件识别封装，默认 `tiny`、CPU、INT8、中文。 | 完整 Windows 问答必须有识别后端。第一轮可沿用 `.[local-asr]` 和 `ASURADA_OPEN_ASR_MODEL_SIZE=tiny` 跑通文件识别。首次会下载模型。用自己的语音样本核对术语、人名和数字后决定模型大小。要改用已有云 ASR，凭据放本机。电脑麦克风要实现 Windows PCM 采集，ESP 可复用自己录好的 WAV。[现有本地 ASR](../../asurada-core/src/asurada/open_asr.py) · [Faster-Whisper](https://github.com/SYSTRAN/faster-whisper) |
| **Windows 系统 TTS** | 用系统语音合成短句，播放并能取消。保留日语台词和中文字幕关系。 | 语音基础版使用 Windows 已安装语言语音。验收日语需要在目标 Windows 确认可选的日语系统音色。可以先独立测试播报和问答，无需下载专用音色包。 |
| **Qwen3-TTS 12Hz 0.6B Base** | 生成原 Asurada 日语音色时使用。Mac 的底模是 `mlx-community/Qwen3-TTS-12Hz-0.6B-Base-4bit`，含语音 tokenizer 约 1.71 GB。 | 复现原音色的新句子才需要。Windows 候选用官方 `Qwen/Qwen3-TTS-12Hz-0.6B-Base` 含 tokenizer，配合 PyTorch 和下节本机音色文件。当前 MLX 目录和 Mac 虚拟环境属于 Mac 运行栈。Windows 需实现适配器注入、说话人向量与参考条件，然后做同句试听。[官方底模](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) · [官方参考音频接口](https://github.com/QwenLM/Qwen3-TTS/blob/main/qwen_tts/inference/qwen3_tts_model.py) |

Mac 当前还安装了 `qwen3:14b`。上述沿用的入口使用的是 8B 和可选的 4B。日本语音底模与 Ollama 文本模型分别下载。

### 先独立验证文本模型

安装并启动 Windows Ollama 后，在 PowerShell 检查 8B 的请求和响应。使用 4B 的路径可以额外下载 4B 并按同样方式测试。

```powershell
ollama pull qwen3:8b
ollama list
$body = @{
    model = 'qwen3:8b'
    messages = @(@{role='user'; content='Reply with one short sentence in Japanese.'})
    stream = $false
    think = $false
} | ConvertTo-Json -Depth 4
(Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:11434/api/chat' -ContentType 'application/json' -Body $body).message.content
```

能返回文本证明 Ollama 在 Windows 可调用。麦克风、ASR、TTS 与机械头仍按各自入口验收。

## 本机音色、座舱和设备文件

| 资源 | 已核实的现状 | Windows 交接内容 |
|---|---|---|
| **现有日语音色的新句子** | 在 Mac 的 `~/.asurada/voice/race-current` 本地包中。音色参数和参考录音未随公开分支发布。 | 私下带走 `ja.safetensors`（86,541 字节，含说话人向量和最后层 Q/V 低秩适配）、`ja-prompt.wav`（210,284 字节）及 `voice.json` 中 `ja.transcript` 的对应文本。保留 `catalog.json` 以复用原台词索引。Windows 本机配置换成自己的解释器与底模路径。原样复制 Mac 的 `voice.json` 会指向 Mac 路径。 |
| **固定日语赛事播报** | 当前 Mac 日语缓存有 2,398 条 WAV，合计约 387 MiB。仓库的日语台词索引和这批可播放文件是两项资产。 | 想直接沿用原声和低延迟，单独复制 `catalog.json` 与完整的 `ja/` 目录并保持文件名。只需要先试语音时，可用系统 TTS 或少量已授权的样本。预录播放仅需 WAV 和支持取消的 Windows 播放器。 |
| **完整 G.S.X 网页座舱** | Mac 的 `output/sites-2026-11-26/telemetry-preview/dist/` 有完整静态目录，检查到 `index.html`、`circuits.html`、`questions.js`，合计约 35 MiB。 | 复制整个 `dist/`，包含子目录中的样式、地图和声音。通过座舱服务器的 `--assets` 指定 Windows 路径。普通仓库仪表可以独立使用。 |
| **ESP 机械头** | 设备端固件、录音／播放协议及电脑伴随进程相互配套。本机密钥文件由配对生成。 | 有相容固件的 ESP 直接连接 Windows，再通过 COM 重新配对。需刷机时，使用匹配版本的 PlatformIO 构建结果或经版本核对的固件文件。运行伴随进程需 Node.js、项目指定的 Playwright 与 Chromium、Python。当前音频链需要 FFmpeg，USB 配对和配网需要 pyserial。密钥和 Wi-Fi 配置在设备或 Windows 本机录入。 |
| **个人档案和历史数据** | 会话、回放和人格成长等状态在本机运行目录或用户指定的数据库。云服务凭据独立配置。 | 干净安装用空的运行目录即可。仅希望延续原驾驶记录和人格进度时，停止写入后备份数据库和所需历史。Windows 上按本机路径配置。 |

## 交付顺序

1. **基础运行**。Windows x64、Python 3.11、F1 25 与公开基线。完成核心适配后验收回放、本机 UDP、策略和网页仪表。
2. **还原当前源码**。同步本地开发基线与匹配的 ESP 工作树文件，确认 Windows 能看到日语赛事代码和机械头问答入口。
3. **跑通完整语音**。Windows 麦克风或 ESP WAV → 中文 ASR → Ollama 8B / 规则问答 → 日文台词及中文字幕 → Windows 系统 TTS 或 ESP 播放。测试首次合成、连续问答、紧急插播、取消、比赛会话切换。
4. **还原专用日语音色**。私下放入适配器、参考音频和文本，验证 Windows 新句子与 Mac 基准的听感。按需迁入预录缓存、完整 G.S.X 静态资源和驾驶档案。

本清单核对了 Git 树、Mac 模型安装和本地文件。Windows 上是否已准备齐全，以目标机运行结果为准。
