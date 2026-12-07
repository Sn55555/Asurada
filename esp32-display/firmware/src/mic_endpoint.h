#pragma once

#include <stdint.h>

// These windows are in 20 ms PCM frames. The web cockpit uses 650 ms.
constexpr unsigned MicFrameMs = 20;
constexpr unsigned QuietFrames = (650 + MicFrameMs - 1) / MicFrameMs;
constexpr unsigned PrerollFrames = 12;
constexpr unsigned MaxUtteranceFrames = 20000 / MicFrameMs;

enum class MicEvent { None, Start, End, Limit };

class MicEndpoint {
 public:
  MicEvent push(uint32_t rms) {
    if (warmup < 8) {
      const auto bounded = rms > 2000 ? 2000 : rms;
      noise = warmup ? (noise * warmup + bounded) / (warmup + 1) : bounded;
      ++warmup;
      return MicEvent::None;
    }
    if (!active) {
      const uint32_t threshold = noise * 3 + 55;
      if (rms >= (threshold < 135 ? 135 : threshold)) {
        if (++onset >= 3) {
          active = true;
          duration = quiet = 0;
          return MicEvent::Start;
        }
      } else {
        onset = 0;
        noise = (noise * 63 + rms + 32) / 64;
      }
      return MicEvent::None;
    }
    const uint32_t threshold = noise * 2 + 40;
    quiet = rms < (threshold < 95 ? 95 : threshold) ? quiet + 1 : 0;
    if (quiet >= QuietFrames) return MicEvent::End;
    if (++duration >= MaxUtteranceFrames - PrerollFrames) return MicEvent::Limit;
    return MicEvent::None;
  }

 private:
  uint32_t noise = 0;
  unsigned warmup = 0, onset = 0, duration = 0, quiet = 0;
  bool active = false;
};
