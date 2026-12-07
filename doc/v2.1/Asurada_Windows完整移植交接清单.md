# Asurada Windows 完整移植交接清单

2026-12-08。和 [Windows 原生移植与验收方案](Asurada_Windows原生移植与验收方案.md) 配套。完整移植以当前 Mac 上的 F1 25 赛事搭档、网页问答和 ESP 日语对话为基准。另列基础版所需资源，方便先在 Windows 跑通。初代 AC 数据接入仍按其自己的协议和计划实施。

## 先检查 Windows 手里的源码版本

当前 `codex/windows-port-plan` 已包含 Mac 工作树的日语赛事语音、网页问答适配层、ESP 机械头伴随进程和配套固件源码，以及本机 `race-current` 的最小日语音色包。Windows 可以从这条分支开始改宿主接口。源码以 Mac 的 `eec5101` 和随后相关工作树改动为基准。

| 功能 | 交接分支已提供 | Windows 侧另需准备 |
|---|---|---|
| F1 25 遥测、状态、策略与普通网页仪表 | 核心、回放样本、赛道 profile、策略、普通仪表及 UDP 入口。 | 按 Windows 方案 A 项实现启动与文件适配。 |
| 日语赛事报位、预录播放和动态查询 | 最新日语台词和注入逻辑，`race_voice.py`、`race_voice_player.py`、`query_voice_player.py`、`race_translation.py`、更新后的 `race_voice_render.py` 与日语音色包。 | Windows 播放后端和动态 TTS 实现。通用底模另下载，完整预录缓存按需带入。 |
| 完整 G.S.X 网页问答 | 座舱后端、Mac 更新后的日语短答与缓存播放逻辑、问答绑定、完整的 `live-dashboard/gsx/` 静态前端和 Mac 参考入口。 | 适配 Windows 网页问答进程与音频流。 |
| ESP 机械头独立日语对话 | `esp32-display/head-voice.mjs`、`head_voice.py`、`head-pairing.mjs`、`discovery.mjs`、`pair_head.py`、`head-local.sh`、`stream.mjs`、配套固件和协议测试。 | Windows 启动入口、中文 ASR 和日语 TTS，配对对应固件的 ESP。 |

安装、固定模型版本、下载命令和 SHA-256 校验见 [日语音色与 Windows 配置](../../asurada-core/voice-packs/ja/README.md)。

## 对齐 Mac 日语语音还缺什么

| 环节 | 当前缺项 | 影响 |
|---|---|---|
| 本地动态合成 | 底模权重未放入 Git。Mac 用固定版 MLX 4-bit。Windows 要另下载官方 PyTorch 底模并实现音色适配器注入和参考音频条件。 | 单独复制日语音色文件、修改解释器路径或使用系统 TTS，均无法还原 Mac 的动态合成链。 |
| 固定播报和动态缓存 | 当前 Mac 的 `ja/` 有 2,402 个 WAV，约 388 MiB，另有 48 个与 WAV 配对的动态翻译文本。未随 Git 检出。按最新源码的 1,964 个不同日语 WAV 文件名检查，已有缓存缺 62 个。 | 若要保留 Mac 已选中的发音和起播速度，把现有缓存独立复制，再补目标场景确实会用到的缺失短句。 |
| 三处 Windows TTS 调用 | 赛事查询 worker、G.S.X 问答、ESP 独立对话仍需要接到 Windows 后端。 | 先离线生成 WAV，再验收比赛内插播、座舱分段音频与 ESP 播放回执。详见 [Windows 原生适配 B 至 D](Asurada_Windows原生移植与验收方案.md#windows-端适配清单)。 |
| 麦克风和耳机 | Windows 采集、断句和 ASR 需替代 Apple Speech。耳机播放、共享 PCM、取消和抢播也需替代 macOS 进程与设备接口。 | ESP 的录音起止检测在固件内，上传的 WAV 仍要由 Windows ASR 识别。用同一段车内噪声录音实测，校准 VAD 和识别。 |
| ESP 主机环境 | FFmpeg、Node.js、Playwright Chromium、串口依赖和配对状态需在 Windows 准备。压缩限幅由环境变量开启，设备自身音量也影响听感。 | 从同一个 WAV 对照 16 kHz 设备 PCM，再确认相同音量下的板载扬声器输出。 |
| 离线音色制作 | 人声分离脚本、原训练素材未入库。已上传的日语参考 WAV 是分离成品，与 Mac 使用的文件一致。 | 直接使用已训练音色，无需重做训练数据。 |

Mac 上的中文适配器和中文预录目录属于中文播报的本机资源。此次交接的专用音色范围是日语，中文 ASR 和中文字幕不依赖那份中文 TTS 音色。

## 模型分别做什么，Windows 去哪里拿

| 模型或引擎 | 当前用途和配置 | 哪一步需要，如何取得 |
|---|---|---|
| **规则策略与赛道数据** | 仓库中的 F1 25 赛道语义、策略和数据合同。 | 基础版必需，随源码检出。接遥测、算策略、显示仪表和跑回放可以在无模型环境先验收。 |
| **LightGBM 策略模型** | 追击、防守、压力、事件影响和策略等辅助候选。远端基线核实有 10 个 `*_model_baseline.txt` 权重文件，24 个引用权重的报告均带资产清单。同一权重可被多个报告引用。 | 基础版可选。对齐 Mac 的模型辅助模式时，从仓库取完整的 `asurada-core/training/reports/` 对应模型与报告，用 `.[models]` 安装运行依赖，保留目录结构。启动核对实际模型就绪，并检查资产散列、特征架构与准入状态。[模型加载与核验](../../asurada-core/src/asurada/model_assets.py) · [依赖清单](../../asurada-core/pyproject.toml) |
| **Ollama `qwen3:8b`** | 现有 ESP 自由对话和 G.S.X 问答使用它生成回答。选用 Ollama 的策略解释与人格 LLM 也可用它。ESP 当前要求输出日文台词加中文译文。 | 要复现现有自由问答时安装 Windows Ollama，然后 `ollama pull qwen3:8b`。Mac 查到当前缓存约 5.2 GB，模型标签随发布可能更新。Windows 先验证本机 11434 API。[Windows 安装](https://docs.ollama.com/windows) · [Qwen3 标签](https://ollama.com/library/qwen3) |
| **Ollama `qwen3:4b`** | 当前实现中用于可选的赛中自由问句理解和日语动态翻译。`ASURADA_RACE_TRANSLATION_MODEL` 可覆盖翻译模型。ESP 自由对话的 8B 已同时生成两种语言。 | 启用这些独立的实时赛事问答路径时，用 `ollama pull qwen3:4b`。Mac 查到当前缓存约 2.5 GB。固定播报文本和单独的 ESP 8B 对话不依赖它。[模型标签](https://ollama.com/library/qwen3) |
| **中文语音识别 ASR** | Mac 机械头和 G.S.X 的主要识别走 Apple Speech。仓库已有 Faster-Whisper 的文件识别封装，默认 `tiny`、CPU、INT8、中文。 | 完整 Windows 问答必须有识别后端。第一轮可沿用 `.[local-asr]` 和 `ASURADA_OPEN_ASR_MODEL_SIZE=tiny` 跑通文件识别。首次会下载模型。用自己的语音样本核对术语、人名和数字后决定模型大小。要改用已有云 ASR，凭据放本机。电脑麦克风要实现 Windows PCM 采集，ESP 可复用自己录好的 WAV。[现有本地 ASR](../../asurada-core/src/asurada/open_asr.py) · [Faster-Whisper](https://github.com/SYSTRAN/faster-whisper) |
| **Windows 系统 TTS** | 用系统语音合成短句，播放并能取消。保留日语台词和中文字幕关系。 | 语音基础版使用 Windows 已安装语言语音。验收日语需要在目标 Windows 确认可选的日语系统音色。可以先独立测试播报和问答，无需下载专用音色包。 |
| **Qwen3-TTS 12Hz 0.6B Base** | 生成原 Asurada 日语音色时使用。Mac 的底模是 `mlx-community/Qwen3-TTS-12Hz-0.6B-Base-4bit`，含语音 tokenizer 约 1.71 GB。模型及 tokenizer 校验见音色包说明。 | 复现原音色的新句子才需要。Windows 候选用官方 `Qwen/Qwen3-TTS-12Hz-0.6B-Base` 含 tokenizer，配合 PyTorch 和下节本机音色文件。当前 MLX 目录和 Mac 虚拟环境属于 Mac 运行栈。Windows 需实现适配器注入、说话人向量与参考条件，然后做同句试听。[官方底模](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base) · [官方参考音频接口](https://github.com/QwenLM/Qwen3-TTS/blob/main/qwen_tts/inference/qwen3_tts_model.py) |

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
| **现有日语音色的新句子** | 由 Mac 的 `~/.asurada/voice/race-current` 导出。交接分支的 `asurada-core/voice-packs/ja/` 已包含最小日语包。 | 从仓库取 `ja.safetensors`（86,541 字节，含说话人向量和最后层 Q/V 低秩适配）、`ja-prompt.wav`（210,284 字节）及 `voice.json` 中 `ja.transcript` 的对应文本。保留 `catalog.json` 以复用原台词索引。Windows 本机配置换成自己的解释器与底模路径。原样复制 Mac 的 `voice.json` 会指向 Mac 路径。 |
| **固定日语赛事播报** | 当前 Mac 日语缓存有 2,402 条 WAV，合计约 388 MiB。仓库的日语台词索引和这批可播放文件是两项资产。 | 想直接沿用原声和低延迟，保留分支提供的 `catalog.json`，另复制 Mac `ja/` 下的 WAV 和匹配的 `.txt`，保持文件名。只需要先试语音时，可用系统 TTS 或少量已授权的样本。预录播放仅需 WAV 和支持取消的 Windows 播放器。 |
| **完整 G.S.X 网页座舱** | 从 Mac 正在使用的静态目录同步到仓库的 `live-dashboard/gsx/`。包括样式、地图、演示回放和声音，约 35 MiB。 | 用 `live-dashboard/cockpit_server.py` 启动，默认用仓库前端。若有更新的前端发布包，可通过 `--assets` 指定目录。 |
| **ESP 机械头** | 设备端固件、录音／播放协议及电脑伴随进程相互配套。本机密钥文件由配对生成。 | 有相容固件的 ESP 直接连接 Windows，再通过 COM 重新配对。需刷机时，使用匹配版本的 PlatformIO 构建结果或经版本核对的固件文件。运行伴随进程需 Node.js、项目指定的 Playwright 与 Chromium、Python。当前音频链需要 FFmpeg，USB 配对和配网需要 pyserial。密钥和 Wi-Fi 配置在设备或 Windows 本机录入。 |
| **个人档案和历史数据** | 会话、回放和人格成长等状态在本机运行目录或用户指定的数据库。云服务凭据独立配置。 | 干净安装用空的运行目录即可。仅希望延续原驾驶记录和人格进度时，停止写入后备份数据库和所需历史。Windows 上按本机路径配置。 |

## 交付顺序

1. **基础运行**。Windows x64、Python 3.11、F1 25 与公开基线。完成核心适配后验收回放、本机 UDP、策略和网页仪表。
2. **还原当前源码**。更新到交接分支的新提交，从同一提交读取日语赛事代码、机械头问答入口和配套固件。
3. **跑通完整语音**。Windows 麦克风或 ESP WAV → 中文 ASR → Ollama 8B / 规则问答 → 日文台词及中文字幕 → Windows 系统 TTS 或 ESP 播放。测试首次合成、连续问答、紧急插播、取消、比赛会话切换。
4. **还原专用日语音色**。使用仓库中的适配器、参考音频和文本，验证 Windows 新句子与 Mac 基准的听感。按需迁入预录缓存和驾驶档案。

本清单核对了 Git 树、Mac 模型安装和本地文件。Windows 上是否已准备齐全，以目标机运行结果为准。
