# Asurada 日语音色

本目录提供当前 Mac 音色包的日语适配器、参考音频、参考文本和台词索引。来源是 Mac 上实际使用的 `race-current`。使用 `SHA256SUMS` 核对版本。

| 文件 | 用途 |
|---|---|
| `ja.safetensors` | 已训练的说话人向量和 Talker 最后一层 Q/V 低秩适配器 |
| `ja-prompt.wav` | 日语参考音频 |
| `voice.json.example` | 参考文本、文件名及配置字段 |
| `catalog.json` | 现行源码的中日文台词索引，保留原 Mac 包可识别的历史台词键 |

仓库提供日语音色参数和处理过的参考音频。预录 WAV、动态缓存和通用 TTS 底模需要另外准备。固定播报和动态合成是两个验收项。

## Mac 实际底模与 Windows 候选底模

| 用途 | 模型与固定版本 | 两个权重文件的大小 |
|---|---|---|
| 复现当前 Mac 听感 | [MLX 0.6B Base 4-bit](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-0.6B-Base-4bit/tree/0d6bb6fe33f92d47a507e23b9148940e8366ab5b)，4-bit、group size 64，本机 MLX 0.32.4、mlx-audio 0.6.6 | 主权重约 977 MiB，语音 tokenizer 约 651 MiB |
| Windows 原生动态合成候选 | [官方 Qwen3-TTS 12Hz 0.6B Base](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-0.6B-Base/tree/5d83992436eae1d760afd27aff78a71d676296fc)，供 PyTorch 后端加载 | 主权重约 1.70 GiB，语音 tokenizer 约 651 MiB |

两份发布的 `speech_tokenizer/model.safetensors` 校验值相同。主模型权重的格式和精度不同。同一句话必须实测音色、语速和停顿差异。当前 Mac 仓库入口依赖 `mlx` 和 `mlx_audio`，Windows 原生移植需要实现下面的 PyTorch 后端。 [MLX 官方安装支持](https://github.com/ml-explore/mlx/blob/main/docs/src/install.rst)

| SHA-256 校验对象 | 校验值 |
|---|---|
| Mac MLX 主权重 `model.safetensors` | `07dcb37b323614af64624af687876edd5c9a8b442da2a7b549d62f9ba2770ec1` |
| Windows PyTorch 主权重 `model.safetensors` | `180b3b10eb1c9f1b4db7806d5475bae3071c0243c299d49926bab1da3b6946f6` |
| 两者的 `speech_tokenizer/model.safetensors` | `836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258` |

已有 MLX 环境的 Mac 可用以下命令下载完整模型目录，并把本机 `voice.json` 的 `base` 指到该目录。目录还须保留模型与 tokenizer 的配置文件。

```sh
hf download mlx-community/Qwen3-TTS-12Hz-0.6B-Base-4bit \
  --revision 0d6bb6fe33f92d47a507e23b9148940e8366ab5b \
  --local-dir "$HOME/.asurada/models/Qwen3-TTS-12Hz-0.6B-Base-4bit"
```

## 迁移 Mac 已听过的播报

在 Mac 的 `~/.asurada/voice/race-current/ja/` 取 `*.wav` 和有对应 WAV 的同名 `*.txt`，放进 Windows 本机音色目录下的 `ja/`。保留文件名，继续用这条 Windows 分支的 `catalog.json`。同名文本用于缓存中的自由翻译核验。只试听静态报位时，预录 WAV 配合 Windows 播放器即可保留原来的生成结果。现有 Mac 缓存没有覆盖所有源码台词。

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
$expected = @{
    'model.safetensors' = '180b3b10eb1c9f1b4db7806d5475bae3071c0243c299d49926bab1da3b6946f6'
    'speech_tokenizer\model.safetensors' = '836b7b357f5ea43e889936a3709af68dfe3751881acefe4ecf0dbd30ba571258'
}
foreach ($file in $expected.Keys) {
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $ttsModel $file) -ErrorAction Stop).Hash
    if ($actual -ne $expected[$file]) { throw "Model checksum mismatch for $file" }
}
```

### 建立可写的本机音色目录

这些变量和路径供 Windows 后端接入后使用。单独安装 `qwen-tts` 或改写 `voice.json` 仍会命中仓库现有的 Mac 渲染入口。G.S.X 还要将问答脚本中的固定 `~/.asurada/voice/race-current` 改为读取 Windows 配置的同一音色目录。沿用前一段的 `$asuradaRoot`、`$ttsModel` 和 `$ttsPython`。从仓库根目录运行以下命令。若带了已生成的 WAV，将原包中的 `ja/` 放到 `$voicePack` 下面。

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
- Windows 后端使用 Base 的 `create_voice_clone_prompt` 生成参考音频条件，保留 `ref_code`、`ja.transcript` 和 ICL 模式，再用 `asurada_voice` 替换 `ref_spk_embedding`，将该向量从 `[1,1024]` 转为 `[1024]` 后传给 `generate_voice_clone`。 [Qwen 参考条件接口](https://github.com/QwenLM/Qwen3-TTS/blob/main/qwen_tts/inference/qwen3_tts_model.py)
- Talker 最后一层（从零起算的索引 27）包含 `q_proj` 和 `v_proj` 的 `a`、`b` 张量。复现残差 `base(x) + ((x @ a) @ b)`。如在 PyTorch 合并进线性层，使用 `W + b.T @ a.T`，保持权重的输出维在前。官方 PyTorch 底模与现有 Mac MLX 4-bit 使用同规格，最终听感以同句试听为准。
- 对齐 Mac 的日文读法转换、`temperature=0.5`、默认采样种子 42 和少数固定报位的指定种子。采样算法和权重会影响结果。非流式成品保留 24 kHz、16-bit 单声道和句首裁切规则。ESP 下发 16 kHz PCM，可选用同样的增益、压缩与限幅设置。
- 接入赛事的查询 worker、G.S.X 座舱问答和 ESP `head_voice.py speak` 三个实际入口，按各自的接口保留缓存回退、分段音频、首声时间和取消回执。当前分支的这三个入口仍需要 Windows 适配。
- 做同句对比时，Mac 和 Windows 都导出后端直出的 WAV，再核对最终发给设备的 PCM。至少使用一条固定报位、一条含秒差的查询、一条新自由问答，记录实际后端、模型版本、参考文本、适配器是否加载、是否命中缓存和播放设备。系统 TTS 或只用参考 WAV 的克隆可单独验收。 [Mac 生成参数](../../src/asurada/race_voice_render.py#L227) · [ESP 播放处理](../../../esp32-display/radio.mjs#L14)

日语参考 WAV 已经做过离线人声分离，SHA-256 与 Mac 配置指向的参考 WAV 一致。离线 MelRoFormer 脚本和原训练素材在 Mac 的 `output/jp-voice-v1/`，使用现有音色包无需重跑人声分离。Mac 麦克风及 ESP 录音的识别调用 Apple Speech，Windows 采集、VAD、识别和收音降噪要按各自后端验证。

实现参照 [Mac 渲染和适配器注入](../../src/asurada/race_voice_render.py#L57)、[赛事缓存播放](../../src/asurada/race_voice.py)、[机械头对话](../../../esp32-display/head_voice.py) 与 [Windows 适配清单](../../../doc/v2.1/Asurada_Windows原生移植与验收方案.md)。
