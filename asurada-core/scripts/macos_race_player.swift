// Keep only the output device open. The race process never loads a TTS model.
import AVFoundation
import Foundation

let engine = AVAudioEngine()
let node = AVAudioPlayerNode()
let format = AVAudioFormat(standardFormatWithSampleRate: 24000, channels: 1)!
let state = NSLock()
let output = NSLock()
var current = ""
var currentCaption = ""
var firstFrameReported = false

let environment = ProcessInfo.processInfo.environment
let meterPath = environment["ASURADA_VOICE_METER_PATH"].map { URL(fileURLWithPath: $0) }
    ?? environment["ASURADA_RUNTIME_DIR"].map {
        URL(fileURLWithPath: $0).appendingPathComponent("dashboard/voice_meter.json")
    }
let meterQueue = DispatchQueue(label: "asurada.voice-meter")
let mutedProbe = CommandLine.arguments.contains("--probe")
let displayVoicePath = mutedProbe ? nil : meterPath?.deletingLastPathComponent()
    .appendingPathComponent("display_voice.json")
var presentationLatency = 0.0

// Called under state so an earlier clip cannot overwrite a newer start.
func writeDisplayVoice(id: String, event: String, path: String? = nil) {
    guard let destination = displayVoicePath else { return }
    var snapshot: [String: Any] = [
        "id": id,
        "event": event,
        "at_ms": Int(Date().timeIntervalSince1970 * 1000),
    ]
    if let path { snapshot["path"] = path }
    guard let data = try? JSONSerialization.data(withJSONObject: snapshot) else { return }
    try? data.write(to: destination, options: .atomic)
}

func writeMeter(id: String, level: Double, bands: [Double], active: Bool) {
    guard let path = meterPath else { return }
    state.lock()
    let stillPlaying = id == current
    let idle = current.isEmpty
    let caption = active ? currentCaption : ""
    state.unlock()
    guard active ? stillPlaying : idle else { return }
    let snapshot: [String: Any] = [
        "updated_at_ms": Int(Date().timeIntervalSince1970 * 1000),
        "playback_active": active,
        "caption_zh": caption,
        "amplitude_level": level,
        "amplitude_bands": bands,
    ]
    guard let data = try? JSONSerialization.data(withJSONObject: snapshot) else { return }
    try? data.write(to: path, options: .atomic)
}

func clearMeter(_ id: String) {
    if meterPath != nil {
        meterQueue.async { writeMeter(id: id, level: 0, bands: [], active: false) }
    }
}

func meter(_ samples: UnsafePointer<Float>, count: Int, id: String, renderTime: Double) {
    let step = 600
    for start in stride(from: 0, to: count, by: step) {
        let end = min(start + step, count)
        var sum = 0.0
        var lows = [0.0, 0.0, 0.0]
        var bands = [0.0, 0.0, 0.0, 0.0]
        for index in start..<end {
            let sample = Double(samples[index])
            sum += sample * sample
            lows[0] += 0.11 * (sample - lows[0])
            lows[1] += 0.26 * (sample - lows[1])
            lows[2] += 0.50 * (sample - lows[2])
            let low = lows[0]
            let lowerMid = lows[1] - low
            let upperMid = lows[2] - lows[1]
            let high = sample - lows[2]
            bands[0] += low * low
            bands[1] += lowerMid * lowerMid
            bands[2] += upperMid * upperMid
            bands[3] += high * high
        }
        let frames = Double(end - start)
        let level = min(1, max(0, (sqrt(sum / frames) - 0.008) * 7))
        let spectrum = bands.map { min(1, sqrt($0 / frames) * 13) }
        let now = AVAudioTime.seconds(forHostTime: mach_absolute_time())
        let delay = max(0, renderTime + Double(start) / format.sampleRate + presentationLatency - now)
        meterQueue.asyncAfter(deadline: .now() + delay) {
            writeMeter(id: id, level: level, bands: spectrum, active: true)
        }
    }
}

func send(_ data: [String: Any]) {
    guard var bytes = try? JSONSerialization.data(withJSONObject: data) else { return }
    bytes.append(10)
    output.lock()
    FileHandle.standardOutput.write(bytes)
    output.unlock()
}

func finish(_ id: String, _ status: String) {
    state.lock()
    guard id == current && !id.isEmpty else { state.unlock(); return }
    current = ""
    writeDisplayVoice(id: id, event: status)
    state.unlock()
    clearMeter(id)
    send(["id": id, "event": status])
}

engine.attach(node)
engine.connect(node, to: engine.mainMixerNode, format: format)
if let path = meterPath {
    try? FileManager.default.createDirectory(at: path.deletingLastPathComponent(),
                                             withIntermediateDirectories: true)
    clearMeter("")
    writeDisplayVoice(id: "", event: "idle")
}
if mutedProbe || environment["ASURADA_RACE_PLAYER_SILENT"] == "1" {
    engine.mainMixerNode.outputVolume = 0
}
do {
    node.installTap(onBus: 0, bufferSize: 480, format: format) { buffer, stamp in
        guard let samples = buffer.floatChannelData?[0], stamp.isHostTimeValid else { return }
        let count = Int(buffer.frameLength)
        let render = AVAudioTime.seconds(forHostTime: stamp.hostTime)
        var first: Int?
        state.lock()
        let id = current
        if !id.isEmpty && !firstFrameReported {
            first = (0..<count).first { abs(samples[$0]) > 0.01 }
            if first != nil { firstFrameReported = true }
        }
        state.unlock()
        guard !id.isEmpty else { return }
        if let offset = first {
            let voiced = render + Double(offset) / format.sampleRate
            send(["event": "voiced", "id": id, "render_host_s": voiced,
                  "presentation_s": engine.outputNode.presentationLatency,
                  "presentation_wall_ms": (Date().timeIntervalSince1970 + voiced
                    - AVAudioTime.seconds(forHostTime: mach_absolute_time()) + presentationLatency) * 1000])
        }
        if meterPath != nil { meter(samples, count: count, id: id, renderTime: render) }
    }
}

do {
    engine.prepare()
    try engine.start()
    presentationLatency = engine.outputNode.presentationLatency
    node.play()
    send(["event": "ready"])
} catch {
    send(["event": "device_failed"])
    exit(1)
}
let observer = NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange,
                                                      object: engine, queue: nil) { _ in
    // Invalidate scheduled buffers on route change; the owner can reopen on the next call.
    exit(2)
}
while let line = readLine() {
    guard let data = line.data(using: .utf8),
          let cmd = try? JSONSerialization.jsonObject(with: data) as? [String: String],
          let id = cmd["id"] else { continue }
    if cmd["op"] == "stop" {
        state.lock()
        let matches = current == id
        if matches {
            current = ""
            writeDisplayVoice(id: id, event: "cancelled")
        }
        state.unlock()
        if matches {
            node.stop()
            node.play()
            clearMeter(id)
            send(["event": "cancelled", "id": id])
        }
        continue
    }
    guard let path = cmd["path"] else { continue }
    do {
        let file = try AVAudioFile(forReading: URL(fileURLWithPath: path))
        guard file.processingFormat.sampleRate == format.sampleRate,
              file.processingFormat.channelCount == 1 else {
            send(["event": "invalid_format", "id": id]); continue
        }
        state.lock()
        if !current.isEmpty { state.unlock(); send(["event": "busy", "id": id]); continue }
        current = id
        currentCaption = cmd["caption_zh"] ?? ""
        firstFrameReported = false
        writeDisplayVoice(id: id, event: "play", path: path)
        state.unlock()
        node.scheduleFile(file, at: nil, completionCallbackType: .dataPlayedBack) { _ in
            finish(id, "done")
        }
    } catch { send(["event": "file_failed", "id": id]) }
}
NotificationCenter.default.removeObserver(observer)
engine.stop()
