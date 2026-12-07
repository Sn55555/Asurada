# Asurada Voice（本机验收入口）

独立 AppKit 应用承载现有 Python 连续语音循环，通过 LaunchServices 启动，使 macOS 将麦克风和 Speech 权限归属到 `com.asurada.voice`。应用声明 `NSMicrophoneUsageDescription` 和 `NSSpeechRecognitionUsageDescription`；不修改 Codex.app，不改动 TCC 数据库。

在项目根目录运行：

```sh
./script/build_and_run.sh --verify "$PWD/output/user-acceptance/current/runtime"
```

默认运行目录为 `asurada-core/runtime_logs`，也可用第二个参数指定。核心遥测及共享语音服务须先启动。构建脚本在三种模式下都会先请求已运行的 Asurada Voice 退出。`--build-only` 构建并校验签名后结束；`run` 和 `--verify` 还会启动应用，后者再检查进程是否存在。正在比赛并使用连续监听时，重新构建会中断该窗口。产物位于 `output/macos-voice/Asurada Voice.app`，为本机构建并临时签名，未做发行公证。

- 连续聆听：有当前遥测时自动打开麦克风，无需唤醒词。音频可能由 Apple 在线服务处理。
- 停止播报：使用现有语音循环的停止入口。
- 重连语音服务：语音循环退出后重新连接，不创建第二个播放器。
- 关闭窗口：请求语音循环退出；未及时退出时发送中断。

界面及 `voice-app.log` 仅保留有限长度的运行文字记录，不保存原始音频。日志位于所选 runtime 目录。退出窗口即可结束连续监听。

## 本轮验证

2026-09-15：构建、临时签名校验、Info.plist 校验和启动成功。实际通过 Apple Speech 返回 `recognized_partial` 转写，原先缺少用途声明导致的 TCC 崩溃不再出现。首轮转写把“阿斯拉达”识别为“阿斯拉德”，被现有唤醒词规则拒绝；权限入口修复通过不等于唤醒问答已经通过。

## G.S.X 网页座舱

座舱服务使用独立发布的 G.S.X 前端。可从已部署的电脑复制完整的静态目录。本项目开发机使用仓库下的 `output/sites-2026-11-26/telemetry-preview/dist/`。将该目录带到新电脑，包括赛道图、样式和音频子目录。接收端的原始遥测、回放库和话筒录音都无需复制。

在仓库根目录执行以下命令。将 `GSX_DIST` 设置为实际复制位置。启用语音问答时需要先按上文构建语音应用并配置本机语音环境。

```sh
GSX_DIST=output/sites-2026-11-26/telemetry-preview/dist
asurada-core/.venv/bin/python live-dashboard/cockpit_server.py \
  asurada-core/runtime_logs/dashboard/live_payload.json --assets "$GSX_DIST"
```

浏览器打开 `http://127.0.0.1:8766/`。目录根部应包含 `index.html`、`circuits.html` 和 `questions.js`。调试页面由仓库里的 `live-dashboard/static/` 提供。
