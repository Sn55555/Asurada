#pragma once

#include <Arduino.h>

struct VoiceMeter {
  uint8_t active, level, bands[4];
};

bool startRadio();
void setDisplayPeer(IPAddress peer);
VoiceMeter readVoiceMeter();
uint32_t playedClips();
bool micReady();
bool micRequested();
bool micIsListening();
bool micIsSpeaking();
bool micPaused();
void setMicArmed(bool armed);
void toggleMicPause();
uint8_t speakerVolume();
void setSpeakerVolume(uint8_t step);
bool requestSpeakerTest();
