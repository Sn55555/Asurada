#include "../firmware/src/mic_endpoint.h"
#include <assert.h>

int main() {
  MicEndpoint endpoint;
  for (unsigned i = 0; i < 40; ++i) assert(endpoint.push(70) == MicEvent::None);
  assert(endpoint.push(1800) == MicEvent::None);
  assert(endpoint.push(72) == MicEvent::None);
  assert(endpoint.push(570) == MicEvent::None);
  assert(endpoint.push(640) == MicEvent::None);
  assert(endpoint.push(720) == MicEvent::Start);
  for (unsigned i = 0; i < 20; ++i) assert(endpoint.push(65) == MicEvent::None); // Pause within a sentence.
  assert(endpoint.push(800) == MicEvent::None);
  for (unsigned i = 1; i < QuietFrames; ++i) assert(endpoint.push(70) == MicEvent::None);
  assert(endpoint.push(66) == MicEvent::End);
  assert(QuietFrames * MicFrameMs >= 650 && QuietFrames * MicFrameMs < 670);

  MicEndpoint limit;
  for (unsigned i = 0; i < 8; ++i) assert(limit.push(80) == MicEvent::None);
  assert(limit.push(1700) == MicEvent::None);
  assert(limit.push(1700) == MicEvent::None);
  assert(limit.push(1700) == MicEvent::Start);
  for (unsigned i = 1; i < MaxUtteranceFrames - PrerollFrames; ++i) assert(limit.push(1600) == MicEvent::None);
  assert(limit.push(1600) == MicEvent::Limit);
}
