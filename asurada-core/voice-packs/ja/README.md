# Asurada 日语音色

本目录提供当前 Mac 音色包的日语适配器、参考音频、参考文本和台词索引。来源是 Mac 上实际使用的 `race-current`。使用 `SHA256SUMS` 核对版本。

| 文件 | 用途 |
|---|---|
| `ja.safetensors` | 已训练的说话人向量和 Talker 最后一层 Q/V 低秩适配器 |
| `ja-prompt.wav` | 日语参考音频 |
| `voice.json.example` | 参考文本、文件名及配置字段 |
| `catalog.json` | 现行源码的中日文台词索引，保留原 Mac 包可识别的历史台词键 |

完整的 `ja/` 预录 WAV 缓存可从原机器单独复制到运行目录下的音色包。通用 TTS 底模按下文下载。

索引条目代表台词与读音。对要求即时开口的赛事播报，须预先准备对应 WAV，并确认命中缓存或有可用的短句回退。动态问答可单独验证新句子的合成。

以本分支的源码索引核对 Mac 上现有的 `race-current/ja/`，1,964 个不同的日语 WAV 文件名中有 62 个缺少文件。仅复制这份旧缓存时，优先检查实际要用的报位、人格台词和问答句，再补对应的预录音。

## Windows 下载与配置

### 文本模型与中文语音识别

Ollama 负责生成对话文本。现有机械头和完整座舱问答使用 `qwen3:8b`。使用赛事里的自由日语翻译时再准备 `qwen3:4b`。安装并启动 Windows Ollama 后执行下列命令。[Ollama Windows 安装](https://docs.ollama.com/windows)

```powershell
ollama pull qwen3:8b
ollama run qwen3:8b "日本語で短いレース無線の一文を返して。"
# 使用独立日语翻译或赛中语义识别时
ollama pull qwen3:4b
ollama list
```

仓库可以通过 `local-asr` 安装 Faster-Whisper。Windows 第一轮用 CPU INT8 和 `tiny` 文件识别，首次会下载模型，之后可用本机路径离线加载。改大模型前先录一段包含车手名、弯号和秒差的中文语音做对照。ESP 录音已有 WAV 输入，Windows 麦克风采集按移植方案接入。

```powershell
py -3.11 -m venv .venv-win
$corePython = (Resolve-Path .\.venv-win\Scripts\python.exe).Path
& $corePython -m pip install -e '.\asurada-core[dashboard,local-asr]'
$env:PYTHONUTF8 = '1'
$env:ASURADA_OPEN_ASR_MODEL_SIZE = 'tiny'
$env:ASURADA_OPEN_ASR_DEVICE = 'cpu'
$env:ASURADA_OPEN_ASR_COMPUTE_TYPE = 'int8'
$env:ASURADA_OPEN_ASR_LANGUAGE = 'zh'
```

### 合成底模

先按 PyTorch 官方选择器安装与你的 Windows GPU 和驱动匹配的 PyTorch、TorchAudio。CUDA 机型可先用 SDPA 验证完整句合成。以下命令从仓库根目录运行，下载 Qwen 官方 0.6B Base 的固定版本，包含语音 tokenizer。[PyTorch 安装](https://docs.pytorch.org/get-started/locally/) · [Qwen3-TTS 官方底模](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base)

```powershell
py -3.11 -m venv .venv-win-tts
$ttsPython = (Resolve-Path .\.venv-win-tts\Scripts\python.exe).Path
# 在此虚拟环境按 PyTorch 官方选择器安装 torch 和 torchaudio
& $ttsPython -m pip install qwen-tts huggingface_hub
& $ttsPython -c "import torch; print(torch.__version__, torch.cuda.is_available())"

$asuradaRoot = Join-Path $env:LOCALAPPDATA 'Asurada'
$ttsModel = Join-Path $asuradaRoot 'models\Qwen3-TTS-12Hz-0.6B-Base'
$hf = Join-Path (Split-Path $ttsPython) 'hf.exe'
& $hf download Qwen/Qwen3-TTS-12Hz-0.6B-Base `
    --revision 5d83992436eae1d760afd27aff78a71d676296fc `
    --local-dir $ttsModel
Get-Item (Join-Path $ttsModel 'config.json'), (Join-Path $ttsModel 'speech_tokenizer\model.safetensors')
```

### 建立可写的本机音色目录

沿用前一段的 `$asuradaRoot`、`$ttsModel` 和 `$ttsPython`。从仓库根目录运行以下命令。若带了已生成的 WAV，将原包中的 `ja/` 放到 `$voicePack` 下面。

```powershell
$voicePack = Join-Path $asuradaRoot 'voice\ja'
New-Item -ItemType Directory -Path $voicePack -Force | Out-Null
$packSource = (Resolve-Path .\asurada-core\voice-packs\ja).Path
foreach ($name in @('ja.safetensors','ja-prompt.wav','catalog.json')) {
    Copy-Item -LiteralPath (Join-Path $packSource $name) -Destination $voicePack
}
$cfg = Get-Content -Raw -Encoding UTF8 (Join-Path $packSource 'voice.json.example') | ConvertFrom-Json
$cfg.base = $ttsModel
$cfg.python = $ttsPython
[System.IO.File]::WriteAllText((Join-Path $voicePack 'voice.json'), ($cfg | ConvertTo-Json -Depth 5), [System.Text.UTF8Encoding]::new($false))
$env:ASURADA_RACE_VOICE_PACK = $voicePack
$env:ASURADA_RACE_VOICE_LANGUAGE = 'ja'
$env:ASURADA_HEAD_VOICE_DIR = $voicePack
$env:ASURADA_HEAD_PYTHON = $corePython
$env:ASURADA_HEAD_TTS_PYTHON = $ttsPython
```

## Windows 适配应保持的语音行为

- 先读 `catalog.json` 命中预制的日语 WAV。找不到时，按普通短报位或主动问答各自的原规则选择缓存回退或合成。
- 当前 Git 分支提供 Mac 参考实现。Windows 实现将 `asurada_voice` 写入 Qwen 的 `ref_spk_embedding`，保留参考 WAV 及 `ja.transcript` 对应的语音 tokenizer 条件。该向量从 `[1,1024]` 转为 `[1024]`。
- 同一 Talker 的第 27 层包含 `q_proj` 和 `v_proj` 的 `a`、`b` 张量。复现残差 `base(x) + ((x @ a) @ b)`。如在 PyTorch 合并进线性层，使用 `W + b.T @ a.T`，保持权重的输出维在前。官方 PyTorch 底模与现有 Mac MLX 4-bit 使用同规格，最终听感以同句试听为准。
- 先验证 24 kHz 单声道 WAV，再交给调度或 ESP 转成设备用的 16 kHz PCM。预制台词、动态生成和设备播放分别测首声延迟与取消回执。当前分支上的 Apple Speech、MLX、IPC 和播放器仍是待移植入口。

实现参照 [Mac 渲染和适配器注入](../../src/asurada/race_voice_render.py#L57)、[赛事缓存播放](../../src/asurada/race_voice.py)、[机械头对话](../../../esp32-display/head_voice.py) 与 [Windows 适配清单](../../../doc/v2.1/Asurada_Windows原生移植与验收方案.md)。
