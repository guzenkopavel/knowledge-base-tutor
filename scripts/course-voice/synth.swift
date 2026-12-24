// One voice process per local pilot. No file, transcript, cross-turn audio cache or network.
import AVFoundation

struct Request: Decodable {
    let ru: Bool
    let text: String
}

final class Audio {
    private let lock = NSLock()
    private var samples = [Float]()
    private var rate = 0.0
    private var done = false

    func append(_ buffer: AVAudioBuffer) {
        lock.lock()
        defer { lock.unlock() }
        guard let pcm = buffer as? AVAudioPCMBuffer else { exit(2) }
        if pcm.frameLength == 0 {
            done = true
            return
        }
        guard !done, pcm.format.channelCount == 1, let data = pcm.floatChannelData,
              rate == 0 || rate == pcm.format.sampleRate,
              samples.count + Int(pcm.frameLength) <= 6_000_000 else { exit(2) }
        rate = pcm.format.sampleRate
        samples.append(contentsOf: UnsafeBufferPointer(start: data[0], count: Int(pcm.frameLength)))
    }

    func complete() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return done
    }

    func encoded() -> String {
        lock.lock()
        defer { lock.unlock() }
        guard done, rate >= 16000, !samples.isEmpty else { exit(3) }
        // Voice wire format is mono 24 kHz s16le. Preserve duration and amplitude.
        let ratio = rate / 24000
        var output = [Int16]()
        let count = Int((Double(samples.count) / ratio).rounded())
        output.reserveCapacity(count)
        for i in 0..<count {
            let pos = Double(i) * ratio
            let a = Int(pos)
            let b = min(a + 1, samples.count - 1)
            let value = samples[a] + (samples[b] - samples[a]) * Float(pos - Double(a))
            output.append(Int16(clamping: Int((value * 32767).rounded())).littleEndian)
        }
        return output.withUnsafeBytes { Data($0).base64EncodedString() }
    }
}

let synth = AVSpeechSynthesizer()
while let line = readLine() {
    autoreleasepool {
        guard let request = try? JSONDecoder().decode(Request.self, from: Data(line.utf8)),
              let voice = AVSpeechSynthesisVoice(identifier: request.ru
                ? "com.apple.voice.compact.ru-RU.Milena"
                : "com.apple.voice.compact.en-US.Samantha") else { exit(1) }
        let utterance = AVSpeechUtterance(string: request.text)
        utterance.voice = voice
        let audio = Audio()
        synth.write(utterance) { buffer in audio.append(buffer) }
        let deadline = ProcessInfo.processInfo.systemUptime + 18
        while !audio.complete() {
            if ProcessInfo.processInfo.systemUptime > deadline { exit(4) }
            RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.003))
        }
        FileHandle.standardOutput.write(Data((audio.encoded() + "\n").utf8))
    }
}
