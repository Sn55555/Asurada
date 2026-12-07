# Asurada ESP 机械头

当前固件只接收机械头画面，不再切换至仪表或 CB·V。底部显示中文译文，板载扬声器播放原 Asurada 日语音色，头部动画由播放音频驱动。

合成日语期间只显示状态。中文字幕在 ESP 回报第一个有音量的播放帧后显示，播完保留到下一轮。若画面漏掉短促的播放信号，则收到播放完成回执后补显示。

屏幕提示「麦克风已就绪」后直接说话，不需要触屏。ESP 自动检测开口，保留开口前约 240 毫秒的录音，检测到连续约 0.65 秒静音后提交，单句上限 20 秒。识别、思考、播报时暂停收音，结束后自动恢复，轻点屏幕可手动暂停或恢复。没有配对的 Mac 正在连接时，麦克风不会自动打开。

Mac 端复用网页版的 Apple Speech `zh-CN`、术语提示、识别候选和人名确认。区别是 ESP 先断句，再把这一段音频整段交给 Apple Speech，网页版直接送实时麦克风流。首次使用需在 macOS 提示中允许 **Asurada Head Speech** 使用语音识别。它不请求使用 Mac 麦克风，也没有强制 Apple Speech 离线。原始录音不长期保存。

屏幕上滑加 10%、下滑减 10%，初始 70%，0% 为静音。音量短暂显示在机械头上方，约 1.5 秒后存入设备，重启保留。按住屏幕约一秒再松手会播放本地测试音，无需 Mac 在线。录音或播报期间不插入测试音。

右上角显示板载电池的百分比，充电时图标为绿色并带加号。没有接电池或电量数据无效时显示 `--%`。这项显示不依赖网络。

排查只有字幕没有声音时，先滑到 80%，长按听测试音。若测试音响、回复不响，看屏幕提示与终端 `head_voice_error`（区分日语合成和音频送达），或 `head_reply_pcm`（已生成非静音音频）。如果测试音也不响，可发串口 `TONE` 和 `STATUS`，查看 `SPEAKER_TEST_PCM_OK`、`SPEAKER_I2S_FAIL` 或 `SPEAKER_INIT_FAIL`。PCM 成功只证明数据写入 I²S，不代表扬声器实际发声。

Mac 与 ESP 在同一个 Wi-Fi 下，从 **macOS 终端**在仓库根目录运行：

```sh
bash esp32-display/head-local.sh --flash
```

脚本先核对上次设备的 MAC，只更新 `0x20000` 应用分区，不擦 Wi-Fi 设置，随后通过 USB 配对。刷过后只需运行 `bash esp32-display/head-local.sh`。Mac 用当前网卡的子网广播和 Bonjour 自动找设备，重新连接时也重新查找，不写死 IP。可以用 `--serial-ip` 从 USB 读取当前 IP，或用 `--host DEVICE_IP` 手动指定。若换了 Mac，可用 `--pair` 重新配对。

### 用 iPhone 热点测试

1. 在 iPhone 打开「个人热点」和「允许其他人加入」。若有「最大兼容性」，建议开启，让 ESP 能用 2.4 GHz 连入。Mac 也加入这个热点。
2. USB 接着 ESP，从仓库根目录运行 `~/.platformio/penv/bin/python esp32-display/provision.py --dialog`，输入热点的 Wi-Fi 名称和密码。若有多个 USB 串口，追加 `--port /dev/cu.usbmodem1301` 或实际端口。
3. 首次跑 `bash esp32-display/head-local.sh --flash`，已经刷写并配对则不加 `--flash`。终端出现 `connected` 与 `auto_mic:true` 后，等屏幕提示就绪，直接说一句话，停顿等日语回答。

若自动发现失败，先用 `bash esp32-display/head-local.sh --serial-ip` 区分发现失败和两台设备不能直连。若 IP 直连也不通，可换回原 Wi-Fi，或让 Mac 连接 ESP 的 `Asurada-Display` 热点并指定 `--host 192.168.4.1`。

语音由 Mac 上的 Apple Speech、Ollama 的 `qwen3:8b` 和已有日语音色处理。脚本默认复用 `asurada-core/.venv`、`~/.asurada/voice/asurada-zh-v1/.venv` 与 `~/.asurada/voice/race-current`。无需启动比赛 UDP 服务，不使用 Mac 麦克风或扬声器，也不读取实时赛事遥测。

终端显示 `head_hardware` 且麦克风、扬声器均为 `true` 表示驱动初始化成功。实机验收看一轮中是否依次出现 `mic_recorded`、`head_model_reply`、`head_answer_played`，并实际看到中文字幕、听见设备播报。

## 历史三页固件及旧语音播放链路

下文的滑动切页、仪表和 CB·V 是历史版行为，配网方式与显示传输协议仍适用。旧页面可在 Mac 端预览。

Asurada 车载显示适配器。ESP 开机进入主仪表，左滑依次切换机械头和 CB·V，右滑返回。三页适配圆屏，主仪表和机械头采用无外框布局，CB·V 使用网页版的完整外壳、纯黑底和 320 像素动画素材。

电脑上的伴随进程复用新版网页驾驶舱的 Canvas 主仪表、机械头、CB·V 与演示数据，输出 466×466 RGB565。ESP 负责触屏、屏幕和板载扬声器，通过同一局域网连接电脑。遥测画面的 32×32 变化区域可压缩传输，ESP 在 PSRAM 组帧、校验 CRC32 后更新 CO5300。超过 2.5 秒无帧显示 LINK LOST，主仪表数据超过 2.5 秒未更新显示 NO LIVE DATA。

原生赛事播放器在运行目录的 `dashboard/display_voice.json` 发布已接受的 WAV 和取消状态。伴随进程把这条实际播报转为 16 kHz PCM，经 TCP 19751 送到 ESP。ESP 从输出音频计算灯条和 CB·V 所用的电平，语言随原赛事语音包设置，使用日语包时板载扬声器也播放日语。电脑本身继续按原配置播报。

## 已确认硬件

- 连接设备 MAC `a0:f2:62:e3:0a:04`，ESP32-S3R8，32 MB Flash。
- Dragon Radar 工程的 Waveshare ESP32-S3-Touch-AMOLED-1.75C。
- CO5300，466×466；QSPI CS12 / CLK38 / D0..D3=4..7，RESET2，x offset 6。
- 引脚和初始化来自 `dragonBall_Radar/firmware/DragonRadar/ui/UiDeviceOwner.cpp` 和 `pin_config.h`。

## 构建及启动

固件依赖由 `firmware/platformio.ini` 固定。首次构建下载 pioarduino 55.03.38（Arduino 3.3.8）、Arduino GFX 1.7.0 和 SensorLib 0.3.3。构建脚本在项目本地的 SensorLib 副本中应用 CST92xx 触屏补丁，保留 I²C 读失败与手指正常抬起的区分。

在 Windows 的仓库根目录，可独立于电脑端语音适配先构建固件并安装伴随进程所需的浏览器。

```powershell
py -3.11 -m pip install platformio==6.1.19
py -3.11 -m platformio run -d esp32-display/firmware -e amoled175c
Push-Location esp32-display
npm install
npx playwright install chromium
Pop-Location
```

Windows 的 COM 配对和 Windows 语音后端按 [移植方案](../doc/v2.1/Asurada_Windows原生移植与验收方案.md) 实现。已有相容固件的 ESP 可以先用于局域网画面验收。

macOS 的预览仍可使用以下方式启动。

```sh
~/.platformio/penv/bin/pio run -d esp32-display/firmware
cd esp32-display
npm install
npx playwright install chromium
node stream.mjs --host DEVICE_IP
node --test protocol.test.mjs
```

已有浏览器可用 `ASURADA_PLAYWRIGHT` 指向 Playwright 包、`ASURADA_CHROMIUM` 指向 Chromium 可执行文件。声音转码需要 FFmpeg，可用 `ASURADA_FFMPEG` 指定路径。
伴随进程读取 `$ASURADA_RUNTIME_DIR/dashboard/live_payload.json`，或在环境变量未设置时使用原工程的 `asurada-core/runtime_logs/dashboard/live_payload.json`。运行在其他目录时用 `--feed FILE` 指定正在写入的遥测文件，语音状态默认取该文件同目录。可用 `--voice-state FILE` 对应自定义的 `ASURADA_VOICE_METER_PATH`。

如使用之前编译的 macOS 赛事播放器，需要用当前的 [macos_race_player.swift](../asurada-core/scripts/macos_race_player.swift) 重新编译替换，再启动原语音服务。可通过 `ASURADA_RACE_NATIVE_PLAYER` 指向新二进制。`ASURADA_RACE_VOICE_LANGUAGE=ja` 选择日语。

演示模式使用项目里的日语演示台词和完整 CB·V 序列。先滑到 CB·V 页，再以 `--demo` 重连伴随进程，每次连接播放一轮。
`--mute` 使 ESP 扬声器静音，并保留音量驱动的动画。启动开发用原生赛事播放器时设置 `ASURADA_RACE_PLAYER_SILENT=1`，可以同时静音电脑上的测试播报。
小扬声器环境可在伴随进程设置 `ASURADA_ESP_VOLUME_BOOST_DB`（0 到 18 dB）。`ASURADA_ESP_SPEECH_COMPRESS=1` 可抬高语音的平均音量。两项只处理发送给 ESP 的音频，保留峰值余量。
指定 `--feed FILE` 可使用隔离回放；回放必须加 `--label REPLAY`，不得作为实时游戏验收。
`--preview FILE.png --page main|head|cbv` 输出对应页面的电脑预览。

## 配网

串口 115200，发送 `WIFI\t网络名\t密码\n`，网络配置存入独立 `asurada-display` NVS 命名空间。
本机安全输入可运行 `~/.platformio/penv/bin/python esp32-display/provision.py --dialog`，密码不作为命令行参数，也不输出到日志。
`STATUS\n` 返回设备 IP、帧数、当前页面、触屏和音频状态。不要把密码提交到仓库或打印进日志。
备用热点 `Asurada-Display` / `Asurada19750`，IP `192.168.4.1`。TCP 19750 用于画面，隶属同一连接来源的 TCP 19751 用于语音。

## 回放

`replay_check.py --capture FILE.jsonl --seconds 180` 将原始录制数据按接收时间送入本机 20779 UDP，再走原 Asurada 解码与 feed 输出。
日志与 feed 写入 `output/esp32-display/replay`，不覆盖原运行日志。

## 恢复与历史验收

`output/esp32-display/original-first16mb.bin` 是刷写前 ROM 读取的前 16 MB；哈希见 `backup-manifest.json`。
它覆盖本次刷写的全部区域、NVS、OTA 元数据与 app0。后 16 MB 未备份也未写入。
恢复时只写这个备份到 0，不能全片擦除。备份包含设备配置，不应公开发布。

已完成：固件编译、写入哈希校验、串口 STATUS、4 项传输协议测试、电脑端缩放预览；120 秒真实录制 UDP 回放共 24760 包，经原解码链路输出隔离 feed。证据见 `output/esp32-display/acceptance.json`。
实机进展：设备已连接现有 Wi-Fi，IP `192.168.71.19`；录制行驶数据已在实机显示，连续帧 ACK/CRC 通过，显示流重启后可重新连接。用户已确认无外框黑色仪表效果符合要求。

优化版已经部署，写入哈希验证通过。用户确认动态显示正常，没有残影或闪烁。行驶回放统计：动态更新中位数 7.13 FPS、141 ms，屏幕提交中位数 7 ms，13 个统计窗口中最大窗口 p95 为 201 ms；无帧 CRC 错误。详细数据见 `output/esp32-display/performance.json`。

完成后已切回原 Asurada 实时入口：UDP 20778，原 `live_payload.json`，屏幕 IP 为 `192.168.71.19`。当前没有新的游戏数据输入，显示 NO LIVE DATA。实机动态验收使用真实录制遥测，尚未进行一次新的游戏会话测试。

这块板上传后曾停在下载模式；使用下面的 Espressif 复位命令成功退出并自动恢复已保存的 Wi-Fi：

```sh
~/.platformio/penv/bin/python -m esptool --port /dev/cu.usbmodem101 --before no-reset --after watchdog-reset --connect-attempts 1 chip-id
```

当前系统重新启动时，先运行原 `asurada-core/main.py --live-udp`，再运行显示流。原 core 启动会重置 `session_log.jsonl`，需要保留旧会话时先备份。
