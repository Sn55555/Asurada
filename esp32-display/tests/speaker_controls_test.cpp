#include "../firmware/src/speaker_controls.h"
#include <assert.h>

int main() {
  assert(headGesture(0, 0, 80, false, false) == HeadGesture::Tap);
  assert(headGesture(0, 0, 720, false, false) == HeadGesture::TestTone);
  assert(headGesture(14, -75, 400, true, false) == HeadGesture::Louder);
  assert(headGesture(-11, 75, 400, true, false) == HeadGesture::Quieter);
  assert(headGesture(80, 15, 400, true, false) == HeadGesture::None);
  assert(headGesture(70, -65, 400, true, false) == HeadGesture::None);
  assert(headGesture(2, -80, 400, true, true) == HeadGesture::None);
  assert(adjustVolume(0, -1) == 0 && adjustVolume(10, 1) == 10);
  assert(adjustVolume(DefaultVolumeStep, 1) == 8 && adjustVolume(7, -1) == 6);
  assert(speakerGain(0) == 0 && speakerGain(10) == 32768);
  for (uint8_t i = 1; i <= MaxVolumeStep; ++i) assert(speakerGain(i - 1) < speakerGain(i));
}
