#include "radio.h"
#include "speaker_controls.h"
#include "mic_endpoint.h"

#include <WiFi.h>
#include <Wire.h>
#include <atomic>
#include <driver/i2s_std.h>

namespace {
constexpr int Amplifier = 46;
constexpr uint32_t SampleRate = 16000;
constexpr size_t BlockSamples = 320;
constexpr uint32_t MaxBytes = SampleRate * sizeof(int16_t) * 45;
// Close to DragonRadar's 76% codec preset. The user volume is applied to PCM.
constexpr uint8_t SpeakerDacVolume = 0xc0;
WiFiServer radioServer(19751);
i2s_chan_handle_t transmitter = nullptr;
i2s_chan_handle_t receiver = nullptr;
std::atomic<uint32_t> displayPeer{0}, meter{0}, completed{0};
std::atomic<uint8_t> volumeStep{DefaultVolumeStep};
std::atomic<bool> speakerTestPending{false};
enum MicState : uint8_t { Idle, Listening, Speaking, Ready };
std::atomic<MicState> mic{Idle};
std::atomic<bool> micArmed{false}, micPause{false};
std::atomic<uint32_t> lastArm{0};
bool microphoneOnline = false;
bool receiverEnabled = false;
int16_t *utterance = nullptr;
int16_t preroll[PrerollFrames][BlockSamples];
unsigned prerollAt = 0, prerollCount = 0, utteranceFrames = 0;
uint32_t readyAt = 0, quietUntil = 0;
MicEndpoint endpoint;

bool writeRegister(uint8_t address, uint8_t reg, uint8_t value) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

bool changeRegister(uint8_t address, uint8_t reg, uint8_t mask, uint8_t value) {
  Wire.beginTransmission(address);
  Wire.write(reg);
  if (Wire.endTransmission(false) || Wire.requestFrom(address, uint8_t(1)) != 1) return false;
  return writeRegister(address, reg, (Wire.read() & ~mask) | value);
}

bool startCodec() {
  // Waveshare 1.75C ALDO1 and ES8311 register values from DragonRadar.
  if (!changeRegister(0x34, 0x92, 0x1f, 0x1c) ||
      !changeRegister(0x34, 0x90, 0x01, 0x01)) return false;
  delay(10);
  for (uint8_t reset : {0x1f, 0x00, 0x80}) {
    if (!writeRegister(0x18, 0x00, reset)) return false;
  }
  if (!writeRegister(0x18, 0x01, 0x3f) ||
      !changeRegister(0x18, 0x06, 0x1f, 0x03)) return false;
  constexpr uint8_t registers[][2] = {
    {0x02, 0x00}, {0x03, 0x10}, {0x04, 0x10}, {0x05, 0x00},
    {0x07, 0x00}, {0x08, 0xff}, {0x09, 0x0c}, {0x0a, 0x0c},
    {0x0d, 0x01}, {0x0e, 0x02}, {0x12, 0x00}, {0x13, 0x10},
    {0x1c, 0x6a}, {0x37, 0x08}, {0x17, 0xc8}, {0x14, 0x1a},
    {0x16, 0x03}, {0x32, SpeakerDacVolume},
  };
  for (const auto &reg : registers) {
    if (!writeRegister(0x18, reg[0], reg[1])) return false;
  }
  return changeRegister(0x18, 0x31, 0x60, 0);
}

bool startMicCodec() {
  // DragonRadar AudioPipeline.cpp: ES7210 MIC1/MIC2 on SDOUT1, 16 kHz
  // Philips stereo, 4.096 MHz MCLK, +24 dB gain on both physical inputs.
  constexpr uint8_t ADC = 0x40;
  auto set = [](uint8_t reg, uint8_t val) { return writeRegister(ADC, reg, val); };
  auto update = [](uint8_t reg, uint8_t mask, uint8_t val) { return changeRegister(ADC, reg, mask, val); };
  if (!set(0x00, 0xff) || !set(0x00, 0x41) || !set(0x01, 0x3f) ||
      !set(0x09, 0x30) || !set(0x0a, 0x30) || !set(0x23, 0x2a) ||
      !set(0x22, 0x0a) || !set(0x20, 0x0a) || !set(0x21, 0x2a) ||
      !update(0x08, 0x01, 0) || !set(0x40, 0x43) || !set(0x41, 0x70) ||
      !set(0x42, 0x70) || !set(0x02, 0xc1) || !set(0x07, 0x20) ||
      !set(0x04, 0x01) || !set(0x05, 0)) return false;
  for (uint8_t reg = 0x43; reg <= 0x46; ++reg) {
    if (!update(reg, 0x1f, 0)) return false;
  }
  if (!set(0x4b, 0xff) || !set(0x4c, 0xff) || !update(0x01, 0x0b, 0) ||
      !set(0x4b, 0) || !update(0x43, 0x10, 0x10) || !update(0x44, 0x10, 0x10) ||
      !update(0x11, 0xe3, 0x60) || !set(0x12, 0) || !update(0x43, 0x0f, 8) ||
      !update(0x44, 0x0f, 8) || !set(0x06, 0) || !set(0x40, 0x43)) return false;
  for (uint8_t reg = 0x47; reg <= 0x4a; ++reg) {
    if (!set(reg, 0x08)) return false;
  }
  return set(0x4b, 0) && set(0x4c, 0xff) && set(0x00, 0x71) && set(0x00, 0x41);
}

bool startI2S() {
  i2s_chan_config_t config = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_1, I2S_ROLE_MASTER);
  config.dma_desc_num = 3;
  config.dma_frame_num = 160;
  config.auto_clear = true;
  if (i2s_new_channel(&config, &transmitter, &receiver) != ESP_OK) return false;
  i2s_std_config_t standard = {
    .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(SampleRate),
    .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
    .gpio_cfg = {
      .mclk = GPIO_NUM_16, .bclk = GPIO_NUM_9, .ws = GPIO_NUM_45,
      .dout = GPIO_NUM_8, .din = GPIO_NUM_10,
    },
  };
  // Match the Arduino/DragonRadar ordering: establish the TX clock leader
  // before configuring the RX follower of the same duplex bus.
  return i2s_channel_init_std_mode(transmitter, &standard) == ESP_OK &&
         i2s_channel_enable(transmitter) == ESP_OK &&
         i2s_channel_init_std_mode(receiver, &standard) == ESP_OK;
}

bool receive(WiFiClient &voice, uint8_t *out, size_t remaining) {
  const auto start = millis();
  const auto peer = static_cast<uint32_t>(voice.remoteIP());
  while (remaining && peer == displayPeer.load() && millis() - start < 500) {
    int length = voice.read(out, remaining);
    if (length > 0) {
      out += length;
      remaining -= length;
    } else {
      if (!voice.connected()) return false;
      delay(1);
    }
  }
  return remaining == 0;
}

uint8_t energy(float squares, size_t count, float gain, float floor = 0) {
  const float level = (sqrtf(squares / count) - floor) * gain;
  return static_cast<uint8_t>(constrain(level, 0.0f, 1.0f) * 63 + 0.5f);
}

bool mayListen() {
  return microphoneOnline && micArmed.load() && !micPause.load() && displayPeer.load() &&
         millis() - lastArm.load() < 1800;
}

void stopListening() {
  if (receiverEnabled) i2s_channel_disable(receiver);
  receiverEnabled = false;
  endpoint = MicEndpoint{};
  prerollAt = prerollCount = utteranceFrames = 0;
  mic.store(Idle);
}

void listenStep() {
  const bool coolingDown = quietUntil && int32_t(millis() - quietUntil) < 0;
  if (!coolingDown) quietUntil = 0;
  if (!mayListen() || coolingDown) {
    if (mic.load() != Idle || receiverEnabled) stopListening();
    return;
  }
  if (mic.load() == Ready) {
    if (millis() - readyAt > 3000) stopListening();
    return;
  }
  if (!receiverEnabled) {
    if (i2s_channel_enable(receiver) != ESP_OK) {
      Serial.println("MIC_I2S_ENABLE_FAIL");
      quietUntil = millis() + 1500;
      return;
    }
    receiverEnabled = true;
    mic.store(Listening);
  }
  int16_t stereo[BlockSamples * 2], mono[BlockSamples];
  size_t length = 0;
  if (i2s_channel_read(receiver, stereo, sizeof stereo, &length, 55) != ESP_OK ||
      length != sizeof stereo) {
    Serial.println("MIC_I2S_READ_FAIL");
    stopListening();
    quietUntil = millis() + 500;
    return;
  }
  // Remove each channel's DC bias before comparing signal energy.
  int32_t mean[2] = {};
  for (size_t i = 0; i < BlockSamples * 2; ++i) mean[i % 2] += stereo[i];
  for (auto &value : mean) value /= int32_t(BlockSamples);
  uint64_t power[2] = {};
  for (size_t i = 0; i < BlockSamples * 2; ++i) {
    int32_t sample = stereo[i] - mean[i % 2];
    power[i % 2] += int64_t(sample) * sample;
  }
  const int channel = power[1] > 2 * power[0] ? 1 : 0;
  for (size_t i = 0; i < BlockSamples; ++i) mono[i] = int16_t(constrain(stereo[i * 2 + channel] - mean[channel], -32768, 32767));
  const auto event = endpoint.push(uint32_t(sqrtf(float(power[channel]) / BlockSamples)));
  if (mic.load() == Listening) {
    memcpy(preroll[prerollAt], mono, sizeof mono);
    prerollAt = (prerollAt + 1) % PrerollFrames;
    if (prerollCount < PrerollFrames) ++prerollCount;
    if (event != MicEvent::Start) return;
    for (unsigned i = 0; i < prerollCount; ++i) {
      const unsigned index = (prerollAt + PrerollFrames - prerollCount + i) % PrerollFrames;
      memcpy(utterance + utteranceFrames++ * BlockSamples, preroll[index], sizeof mono);
    }
    mic.store(Speaking);
    return;
  }
  memcpy(utterance + utteranceFrames++ * BlockSamples, mono, sizeof mono);
  if (event == MicEvent::End || event == MicEvent::Limit || utteranceFrames >= MaxUtteranceFrames) {
    i2s_channel_disable(receiver);
    receiverEnabled = false;
    readyAt = millis();
    mic.store(Ready);
    Serial.printf("MIC_ENDPOINT reason=%s frames=%u\n", event == MicEvent::End ? "silence" : "limit", utteranceFrames);
  }
}

void deliverMic(WiFiClient &voice) {
  if (!micRequested() || !mayListen()) return;
  const auto peer = static_cast<uint32_t>(voice.remoteIP());
  int16_t frame[BlockSamples + 1];
  frame[0] = sizeof(frame) - sizeof(frame[0]);
  auto packet = reinterpret_cast<const uint8_t *>(frame);
  bool ok = voice.write("MI16", 4) == 4;
  unsigned blocks = 0;
  while (ok && blocks < utteranceFrames && peer == displayPeer.load() && mayListen() && voice.connected()) {
    memcpy(frame + 1, utterance + blocks * BlockSamples, BlockSamples * sizeof(int16_t));
    ok = voice.write(packet, sizeof frame) == sizeof frame;
    ++blocks;
  }
  ok = ok && blocks == utteranceFrames && peer == displayPeer.load() && mayListen() &&
       voice.connected() && voice.write("\0\0", 2) == 2;
  stopListening();
  quietUntil = millis() + 400;
  Serial.printf("MIC_%s blocks=%u\n", ok ? "DONE" : "FAIL", blocks);
}

bool writeSpeaker(const int16_t *mono, size_t count, int32_t &gain) {
  int16_t stereo[BlockSamples * 2];
  const int32_t target = speakerGain(speakerVolume());
  for (size_t index = 0; index < count; ++index) {
    const int32_t step = gain + (target - gain) * int32_t(index + 1) / int32_t(count);
    stereo[index * 2] = stereo[index * 2 + 1] = (int32_t(mono[index]) * step) / 32768;
  }
  gain = target;
  const size_t bytes = count * 2 * sizeof(int16_t);
  size_t written = 0;
  const auto result = i2s_channel_write(transmitter, stereo, bytes, &written, 60);
  if (result != ESP_OK || written != bytes) {
    Serial.printf("SPEAKER_I2S_FAIL err=%s written=%u expected=%u\n",
                  esp_err_to_name(result), unsigned(written), unsigned(bytes));
    return false;
  }
  return true;
}

void playSpeakerTest() {
  const auto volume = speakerVolume();
  if (!volume || micIsSpeaking() || micRequested()) return;
  stopListening();
  int16_t mono[BlockSamples];
  int32_t gain = speakerGain(volume);
  constexpr unsigned Total = SampleRate * 3 / 10;
  constexpr unsigned Fade = 240;
  constexpr float Tau = 6.28318530718f;
  digitalWrite(Amplifier, HIGH);
  delay(12); // Let the amplifier settle before feeding the first tone.
  bool ok = true;
  for (unsigned offset = 0; offset < Total && ok; offset += BlockSamples) {
    const unsigned count = min(unsigned(BlockSamples), Total - offset);
    for (unsigned i = 0; i < count; ++i) {
      const unsigned n = offset + i;
      const unsigned envelope = min(Fade, min(n, Total - 1 - n));
      mono[i] = int16_t(sinf(Tau * 660 * n / SampleRate) * 11000 * envelope / Fade);
    }
    ok = writeSpeaker(mono, count, gain);
  }
  if (ok) delay(35);
  digitalWrite(Amplifier, LOW);
  quietUntil = millis() + 350;
  Serial.printf("SPEAKER_TEST_%s volume=%u\n", ok ? "PCM_OK" : "FAIL", unsigned(volume) * 10);
}

bool play(WiFiClient &voice, uint32_t remaining, bool muted) {
  int16_t mono[BlockSamples];
  int32_t gain = speakerGain(speakerVolume());
  float low[3] = {};
  constexpr float response[] = {0.16f, 0.36f, 0.65f};
  bool began = false;

  while (remaining) {
    size_t length = min(remaining, uint32_t(sizeof mono));
    if (!receive(voice, reinterpret_cast<uint8_t *>(mono), length)) break;
    size_t count = length / sizeof(int16_t);
    float sum = 0, bands[4] = {};
    for (size_t index = 0; index < count; ++index) {
      float sample = mono[index] / 32768.0f;
      sum += sample * sample;
      for (int band = 0; band < 3; ++band) low[band] += response[band] * (sample - low[band]);
      const float signals[] = {low[0], low[1] - low[0], low[2] - low[1], sample - low[2]};
      for (int band = 0; band < 4; ++band) bands[band] += signals[band] * signals[band];
    }
    if (!began) {
      if (!muted) {
        digitalWrite(Amplifier, HIGH);
        delay(12);
      }
      began = true;
    }
    uint32_t signal = 1 | (uint32_t(energy(sum, count, 7, 0.008f)) << 1);
    for (int band = 0; band < 4; ++band) {
      signal |= uint32_t(energy(bands[band], count, 13)) << (7 + band * 6);
    }
    if (!writeSpeaker(mono, count, gain)) break;
    meter.store(signal);
    remaining -= length;
  }
  if (!remaining) delay(35); // allow the last DMA blocks to reach the DAC
  digitalWrite(Amplifier, LOW);
  meter.store(0);
  return remaining == 0;
}

void radioLoop(void *) {
  radioServer.begin();
  radioServer.setNoDelay(true);
  for (;;) {
    if (speakerTestPending.exchange(false)) playSpeakerTest();
    auto voice = radioServer.accept();
    if (!voice) {
      listenStep();
      if (!receiverEnabled) delay(4);
      continue;
    }
    uint8_t header[8];
    if (receive(voice, header, sizeof header)) {
      const bool muted = memcmp(header, "MU16", 4) == 0;
      const bool audible = memcmp(header, "AU16", 4) == 0;
      uint32_t length = 0;
      for (int i = 0; i < 4; ++i) length |= uint32_t(header[4 + i]) << (i * 8);
      if (!length && !memcmp(header, "MI16", 4)) {
        deliverMic(voice);
      } else if ((audible || muted) && length && !(length & 1) && length <= MaxBytes) {
        stopListening();
        bool done = play(voice, length, muted);
        quietUntil = millis() + 350;
        if (done) completed.fetch_add(1);
        Serial.printf("VOICE_%s bytes=%lu muted=%d volume=%u\n", done ? "DONE" : "STOP",
                      (unsigned long)length, muted, unsigned(speakerVolume()) * 10);
        if (done) voice.write("DONE", 4);
      }
    }
    voice.stop();
  }
}
} // namespace

bool startRadio() {
  pinMode(Amplifier, OUTPUT);
  digitalWrite(Amplifier, LOW);
  if (!startI2S()) { Serial.println("SPEAKER_INIT_FAIL i2s"); return false; }
  if (!startCodec()) { Serial.println("SPEAKER_INIT_FAIL codec"); return false; }
  utterance = static_cast<int16_t *>(ps_malloc(MaxUtteranceFrames * BlockSamples * sizeof(int16_t)));
  microphoneOnline = utterance && startMicCodec();
  return xTaskCreate(radioLoop, "radio", 6144, nullptr, 2, nullptr) == pdPASS;
}

void setDisplayPeer(IPAddress peer) {
  displayPeer.store(static_cast<uint32_t>(peer));
  if (!static_cast<uint32_t>(peer)) setMicArmed(false);
}

bool micReady() { return microphoneOnline; }
bool micRequested() { return mic.load() == Ready && mayListen(); }
bool micIsListening() { return mic.load() == Listening; }
bool micIsSpeaking() { return mic.load() == Speaking; }
bool micPaused() { return micPause.load(); }
void setMicArmed(bool armed) {
  if (armed) lastArm.store(millis());
  micArmed.store(armed);
}

void toggleMicPause() { micPause.store(!micPause.load()); }

uint8_t speakerVolume() { return volumeStep.load(); }

void setSpeakerVolume(uint8_t step) {
  volumeStep.store(min(step, MaxVolumeStep));
}

bool requestSpeakerTest() {
  if (micIsSpeaking() || micRequested() || meter.load() || !speakerVolume()) return false;
  speakerTestPending.store(true);
  return true;
}

VoiceMeter readVoiceMeter() {
  uint32_t signal = meter.load();
  VoiceMeter result{};
  result.active = signal & 1;
  result.level = (signal >> 1) & 63;
  for (int band = 0; band < 4; ++band) result.bands[band] = (signal >> (7 + 6 * band)) & 63;
  return result;
}

uint32_t playedClips() {
  return completed.load();
}
