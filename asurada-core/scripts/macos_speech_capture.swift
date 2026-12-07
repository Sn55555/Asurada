import AVFoundation
import Foundation
import Speech

struct HeardSegment: Codable {
    let text: String
    let confidence: Float
    let alternatives: [String]
}

struct HeardCandidate: Codable {
    let text: String
    let segments: [HeardSegment]

    init(_ transcription: SFTranscription) {
        text = transcription.formattedString
        segments = transcription.segments.map {
            HeardSegment(text: $0.substring, confidence: $0.confidence,
                         alternatives: Array($0.alternativeSubstrings.prefix(4)))
        }
    }
}

struct RecognitionOutput: Codable {
    let status: String
    let transcript_text: String
    let confidence: Double?
    let started_at_ms: Int64
    let ended_at_ms: Int64
    let locale: String
    let metadata: [String: String]
    let candidates: [HeardCandidate]?
    let name_sounds: [String: String]?
}

final class OneShotSpeechCapture {
    private let localeIdentifier: String
    private let listenTimeout: TimeInterval
    private let silenceTimeout: TimeInterval
    private lazy var audioEngine = AVAudioEngine()
    private var audioTapInstalled = false
    private var recognitionRequest: SFSpeechAudioBufferRecognitionRequest?
    private var recognitionTask: SFSpeechRecognitionTask?
    private var activeRecognizer: SFSpeechRecognizer?
    private var continuation: CheckedContinuation<RecognitionOutput, Never>?
    private var finishTimer: DispatchSourceTimer?
    private var hasFinished = false
    private var awaitingFinal = false
    private var latestTranscript = ""
    private let nameHints: [String]
    private var ranked: [SFTranscription] = []
    private var lastTextChangeMs: Int64?
    private var endpointMs: Int64?
    private var endpointReason: String?
    private let draftPath = ProcessInfo.processInfo.environment["ASURADA_SPEECH_DRAFT_FILE"]
    private var lastDraft = ""
    private var latestConfidence: Double?
    private var startedAtMs: Int64 = 0
    private var lastWordEndMs: Int64?
    private var audioStartMs: Int64 = 0
    private let signalLock = NSLock()
    private var lastSignalMs: Int64?


    init(localeIdentifier: String, listenTimeout: TimeInterval, silenceTimeout: TimeInterval,
         nameHints: [String]) {
        self.localeIdentifier = localeIdentifier
        self.listenTimeout = listenTimeout
        self.silenceTimeout = silenceTimeout
        self.nameHints = nameHints
    }

    @MainActor
    func run(audioFile: URL? = nil) async -> RecognitionOutput {
        let speechStatus = await requestSpeechAuthorization()
        guard speechStatus == .authorized else {
            return makeOutput(
                status: "authorization_denied",
                transcript: "",
                confidence: nil,
                metadata: ["speech_authorization": authorizationLabel(speechStatus)]
            )
        }

        let micAllowed = audioFile == nil ? await requestMicrophoneAccess() : true
        guard micAllowed else {
            return makeOutput(
                status: "microphone_denied",
                transcript: "",
                confidence: nil,
                metadata: ["microphone_access": "denied"]
            )
        }

        guard let recognizer = SFSpeechRecognizer(locale: Locale(identifier: localeIdentifier)), recognizer.isAvailable else {
            return makeOutput(
                status: "recognizer_unavailable",
                transcript: "",
                confidence: nil,
                metadata: ["locale": localeIdentifier]
            )
        }

        startedAtMs = nowMs()
        return await withCheckedContinuation { continuation in
            self.continuation = continuation
            if let audioFile {
                self.startFileRecognition(recognizer: recognizer, audioFile: audioFile)
            } else {
                self.startCapture(recognizer: recognizer)
            }
        }
    }

    private func configure(_ request: SFSpeechRecognitionRequest) {
        request.shouldReportPartialResults = true
        request.contextualStrings = ["前车差距", "后车差距", "前车距离", "后车距离", "轮胎状态",
                                     "这套胎还能跑多久", "轮胎还能撑几圈", "报告车损", "引擎怎么了",
                                     "进站窗口", "前翼", "燃油", "DRS", "ERS"] + nameHints
    }

    private func startFileRecognition(recognizer: SFSpeechRecognizer, audioFile: URL) {
        do {
            // Use the same Apple request type as the web cockpit. The WAV is
            // decoded by this app; the recognition service receives PCM buffers.
            let file = try AVAudioFile(forReading: audioFile, commonFormat: .pcmFormatFloat32, interleaved: false)
            let format = file.processingFormat
            guard file.length > 0, format.sampleRate.isFinite, format.sampleRate > 0,
                  Double(file.length) / format.sampleRate <= 21 else {
                finish(status: "audio_file_error", transcript: "", confidence: nil,
                       metadata: ["error": "Invalid ESP recording duration or format"])
                return
            }
            let request = SFSpeechAudioBufferRecognitionRequest()
            configure(request)
            recognitionRequest = request
            audioStartMs = nowMs()
            startRecognition(recognizer: recognizer, request: request)
            while file.framePosition < file.length {
                let frames = AVAudioFrameCount(min(4096, file.length - file.framePosition))
                guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: frames) else {
                    throw CocoaError(.fileReadCorruptFile)
                }
                try file.read(into: buffer, frameCount: frames)
                guard buffer.frameLength > 0 else { throw CocoaError(.fileReadCorruptFile) }
                request.append(buffer)
            }
            awaitingFinal = true
            request.endAudio()
        } catch {
            finish(status: "audio_file_error", transcript: "", confidence: nil,
                   metadata: errorMetadata(error))
            return
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + listenTimeout) { [weak self] in
            guard let self, !self.hasFinished else { return }
            self.finish(status: self.latestTranscript.isEmpty ? "recognition_timeout" : "recognized_partial",
                        transcript: self.latestTranscript, confidence: self.latestConfidence,
                        metadata: ["timeout": "file_recognition"])
        }
    }

    private func startCapture(recognizer: SFSpeechRecognizer) {
        let request = SFSpeechAudioBufferRecognitionRequest()
        configure(request)
        self.recognitionRequest = request

        let inputNode = audioEngine.inputNode
        let format = inputNode.outputFormat(forBus: 0)
        inputNode.removeTap(onBus: 0)
        inputNode.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, stamp in
            guard let self else { return }
            self.recognitionRequest?.append(buffer)
            guard stamp.isHostTimeValid, let pcm = buffer.floatChannelData?[0],
                  let last = (0..<Int(buffer.frameLength)).last(where: { abs(pcm[$0]) > 0.012 }) else { return }
            let host = AVAudioTime.seconds(forHostTime: stamp.hostTime) + Double(last) / format.sampleRate
            let wall = Date().timeIntervalSince1970 + host - AVAudioTime.seconds(forHostTime: mach_absolute_time())
            self.signalLock.lock()
            self.lastSignalMs = Int64(wall * 1000)
            self.signalLock.unlock()
        }
        audioTapInstalled = true
        startRecognition(recognizer: recognizer, request: request)
        startMicrophone()
    }

    private func startRecognition(recognizer: SFSpeechRecognizer, request: SFSpeechRecognitionRequest) {
        activeRecognizer = recognizer
        recognizer.queue = .main
        recognitionTask = recognizer.recognitionTask(with: request) { [weak self] result, error in
            guard let self else { return }
            if let result {
                let transcript = result.bestTranscription.formattedString.trimmingCharacters(in: .whitespacesAndNewlines)
                if !transcript.isEmpty {
                    if let last = result.bestTranscription.segments.last, last.duration > 0 {
                        self.lastWordEndMs = self.audioStartMs + Int64(1000 * (last.timestamp + last.duration))
                    }
                    if !self.awaitingFinal && transcript != self.latestTranscript {
                        self.lastTextChangeMs = nowMs()
                    }
                    self.latestTranscript = transcript
                    if !self.nameHints.isEmpty {
                        var seen = Set<String>()
                        self.ranked = Array(([result.bestTranscription] + result.transcriptions)
                            .filter { seen.insert($0.formattedString).inserted }.prefix(5))
                    }
                    let confidences = result.bestTranscription.segments.map { Double($0.confidence) }
                    if !confidences.isEmpty {
                        self.latestConfidence = confidences.reduce(0.0, +) / Double(confidences.count)
                    }
                }
                if result.isFinal {
                    self.finish(
                        status: self.latestTranscript.isEmpty ? "no_speech" : "recognized",
                        transcript: self.latestTranscript,
                        confidence: self.latestConfidence,
                        metadata: ["final_result": "true"]
                    )
                    return
                }
            }

            if let error {
                self.finish(
                    status: self.latestTranscript.isEmpty ? "error" : "recognized_partial",
                    transcript: self.latestTranscript,
                    confidence: self.latestConfidence,
                    metadata: self.errorMetadata(error)
                )
            }
        }
    }

    private func startMicrophone() {
        do {
            audioEngine.prepare()
            audioStartMs = nowMs()
            try audioEngine.start()
            if let path = ProcessInfo.processInfo.environment["ASURADA_MIC_READY_FILE"] {
                FileManager.default.createFile(atPath: path, contents: Data())
            }
        } catch {
            finish(
                status: "audio_engine_error",
                transcript: "",
                confidence: nil,
                metadata: ["error": error.localizedDescription]
            )
            return
        }

        let timer = DispatchSource.makeTimerSource(queue: DispatchQueue.main)
        let deadline = DispatchTime.now() + listenTimeout
        timer.schedule(deadline: .now(), repeating: .milliseconds(20), leeway: .milliseconds(3))
        timer.setEventHandler { [weak self] in
            guard let self else { return }
            if .now() >= deadline {
                self.finish(status: self.latestTranscript.isEmpty ? "timeout_no_speech" : "recognized_partial",
                            transcript: self.latestTranscript, confidence: self.latestConfidence,
                            metadata: ["timeout": "listen_timeout"])
                return
            }
            guard !self.awaitingFinal, let change = self.lastTextChangeMs else { return }
            self.signalLock.lock()
            let signal = self.lastSignalMs
            self.signalLock.unlock()
            let now = nowMs()
            let quietMs = self.silenceTimeout * 1000
            if let path = self.draftPath, self.latestTranscript != self.lastDraft,
               let signal, now - signal >= 120, self.latestTranscript.count >= 4 {
                let text = self.latestTranscript.trimmingCharacters(in: .punctuationCharacters)
                let ending = ["吗", "呢", "吧", "呀", "么", "来着", "多少", "多久", "怎么样"]
                if ending.contains(where: { text.hasSuffix($0) }) {
                    self.lastDraft = self.latestTranscript
                    try? self.latestTranscript.write(toFile: path, atomically: true, encoding: .utf8)
                }
            }
            if let signal, Double(now - signal) >= quietMs {
                self.closeInput(reason: "audio_silence")
            } else {
                // A quiet microphone can still produce text. Sustained background
                // sound needs a longer fallback so a delayed partial cannot cut a word.
                let textWaitMs = signal == nil ? quietMs : max(2000, 3 * quietMs)
                if Double(now - change) >= textWaitMs {
                    self.closeInput(reason: signal == nil ? "text_only" : "sustained_sound")
                }
            }
        }
        timer.resume()
        finishTimer = timer
    }

    private func closeInput(reason: String) {
        awaitingFinal = true
        endpointMs = nowMs()
        endpointReason = reason
        audioEngine.stop()
        recognitionRequest?.endAudio()
        // Accept Apple's final immediately, or keep its latest partial after 200 ms.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.20) { [weak self] in
            guard let self, !self.hasFinished else { return }
            self.finish(status: self.latestTranscript.isEmpty ? "timeout_no_speech" : "recognized_partial",
                        transcript: self.latestTranscript, confidence: self.latestConfidence,
                        metadata: ["timeout": "silence_timeout"])
        }
    }

    private func finish(status: String, transcript: String, confidence: Double?, metadata: [String: String]) {
        guard !hasFinished else { return }
        hasFinished = true
        finishTimer?.cancel()
        finishTimer = nil
        recognitionRequest?.endAudio()
        recognitionTask?.cancel()
        activeRecognizer = nil
        if audioTapInstalled {
            audioEngine.stop()
            audioEngine.inputNode.removeTap(onBus: 0)
            audioTapInstalled = false
        }
        var metadata = metadata
        if let endpointMs { metadata["endpoint_requested_ms"] = String(endpointMs) }
        if let endpointReason { metadata["endpoint_reason"] = endpointReason }
        if let lastTextChangeMs { metadata["last_text_change_ms"] = String(lastTextChangeMs) }
        signalLock.lock()
        if let end = lastSignalMs { metadata["last_mic_signal_ms"] = String(end) }
        signalLock.unlock()
        if let end = lastWordEndMs { metadata["last_word_end_ms"] = String(end) }
        let output = makeOutput(
            status: status,
            transcript: transcript,
            confidence: confidence,
            metadata: metadata
        )
        continuation?.resume(returning: output)
        continuation = nil
    }

    private func errorMetadata(_ error: Error) -> [String: String] {
        let failure = error as NSError
        return ["error": failure.localizedDescription, "error_domain": failure.domain,
                "error_code": String(failure.code)]
    }

    private func makeOutput(status: String, transcript: String, confidence: Double?, metadata: [String: String]) -> RecognitionOutput {
        let candidates = ranked.map(HeardCandidate.init)
        var sounds = [String: String]()
        if !candidates.isEmpty {
            let words = candidates.flatMap { [$0.text] + $0.segments.flatMap { $0.alternatives } }
            let chars = Set((nameHints + words).joined().unicodeScalars.filter { (0x3400...0x9fff).contains($0.value) })
                .map(String.init)
            let pinyin = chars.joined(separator: "|").applyingTransform(.mandarinToLatin, reverse: false)?
                .folding(options: .diacriticInsensitive, locale: Locale(identifier: "zh-CN")).lowercased()
            if let parts = pinyin?.components(separatedBy: "|"), parts.count == chars.count {
                for (ch, sound) in zip(chars, parts) { sounds[ch] = sound.trimmingCharacters(in: .whitespaces) }
            }
        }
        return RecognitionOutput(
            status: status,
            transcript_text: transcript,
            confidence: confidence,
            started_at_ms: startedAtMs == 0 ? nowMs() : startedAtMs,
            ended_at_ms: nowMs(),
            locale: localeIdentifier,
            metadata: metadata, candidates: candidates.isEmpty ? nil : candidates,
            name_sounds: sounds.isEmpty ? nil : sounds
        )
    }

    private func requestSpeechAuthorization() async -> SFSpeechRecognizerAuthorizationStatus {
        await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { status in
                continuation.resume(returning: status)
            }
        }
    }

    private func requestMicrophoneAccess() async -> Bool {
        await withCheckedContinuation { continuation in
            AVCaptureDevice.requestAccess(for: .audio) { granted in
                continuation.resume(returning: granted)
            }
        }
    }

    private func authorizationLabel(_ status: SFSpeechRecognizerAuthorizationStatus) -> String {
        switch status {
        case .authorized:
            return "authorized"
        case .denied:
            return "denied"
        case .restricted:
            return "restricted"
        case .notDetermined:
            return "not_determined"
        @unknown default:
            return "unknown"
        }
    }
}

let args = CommandLine.arguments
let locale = argumentValue(args: args, name: "--locale") ?? "zh-CN"
let listenTimeout = Double(argumentValue(args: args, name: "--listen-timeout") ?? "6.0") ?? 6.0
let silenceTimeout = Double(argumentValue(args: args, name: "--silence-timeout") ?? "1.0") ?? 1.0
let audioFile = argumentValue(args: args, name: "--audio-file").map { URL(fileURLWithPath: $0) }
let resultFile = argumentValue(args: args, name: "--result-file").map { URL(fileURLWithPath: $0) }
let hintsJSON = argumentValue(args: args, name: "--hints-file")
    .flatMap { try? Data(contentsOf: URL(fileURLWithPath: $0)) }
    ?? ProcessInfo.processInfo.environment["ASURADA_COCKPIT_NAME_HINTS"]?.data(using: .utf8)
let nameHints = hintsJSON.flatMap { try? JSONDecoder().decode([String].self, from: $0) } ?? []
let capture = OneShotSpeechCapture(
    localeIdentifier: locale,
    listenTimeout: listenTimeout,
    silenceTimeout: silenceTimeout,
    nameHints: nameHints
)

if resultFile != nil {
    DispatchQueue.main.asyncAfter(deadline: .now() + 40) { exit(2) }
}
Task {
    let result = await capture.run(audioFile: audioFile)
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.withoutEscapingSlashes]
    guard let data = try? encoder.encode(result),
          let text = String(data: data, encoding: .utf8) else {
        fputs("{\"status\":\"encoding_error\",\"transcript_text\":\"\",\"confidence\":null,\"started_at_ms\":0,\"ended_at_ms\":0,\"locale\":\"\(locale)\",\"metadata\":{}}\n", stderr)
        exit(1)
    }
    if let resultFile {
        do { try data.write(to: resultFile, options: .atomic) }
        catch { exit(1) }
    } else {
        print(text)
    }
    exit(0)
}

private func argumentValue(args: [String], name: String) -> String? {
    guard let index = args.firstIndex(of: name), index + 1 < args.count else {
        return nil
    }
    return args[index + 1]
}

private func nowMs() -> Int64 {
    Int64(Date().timeIntervalSince1970 * 1000.0)
}

RunLoop.main.run()
