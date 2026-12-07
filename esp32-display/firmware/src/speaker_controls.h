#pragma once

#include <stdint.h>

constexpr uint8_t MaxVolumeStep = 10;
constexpr uint8_t DefaultVolumeStep = 7;
enum class HeadGesture : uint8_t { None, Tap, Louder, Quieter, TestTone };

inline HeadGesture headGesture(int dx, int dy, uint32_t heldMs, bool moved, bool multiTouch) {
  if (multiTouch) return HeadGesture::None;
  const int x = dx < 0 ? -dx : dx;
  const int y = dy < 0 ? -dy : dy;
  if (y >= 50 && y * 2 > x * 3) return dy < 0 ? HeadGesture::Louder : HeadGesture::Quieter;
  if (moved) return HeadGesture::None;
  return heldMs >= 700 ? HeadGesture::TestTone : HeadGesture::Tap;
}

inline uint8_t adjustVolume(uint8_t step, int delta) {
  const int next = int(step) + delta;
  return next < 0 ? 0 : next > MaxVolumeStep ? MaxVolumeStep : next;
}

// 2.5 dB between nonzero steps. 70% is 7.5 dB below the maximum.
inline int32_t speakerGain(uint8_t step) {
  constexpr int32_t q15[] = {0, 2458, 3277, 4369, 5827, 7770, 10362, 13818, 18427, 24573, 32768};
  return q15[step <= MaxVolumeStep ? step : MaxVolumeStep];
}
