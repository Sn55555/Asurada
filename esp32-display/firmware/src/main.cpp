#include <Arduino.h>
#include <Arduino_GFX_Library.h>
#include <Network.h>
#include <WiFi.h>
#include <WiFiUdp.h>
#include <ESPmDNS.h>
#include <Preferences.h>
#include <Wire.h>
#include <TouchDrvCSTXXX.hpp>
#include <esp_rom_crc.h>
#include <esp_random.h>
#include <mbedtls/md.h>
#include <miniz.h>
#include <atomic>
#include "pages.h"
#include "radio.h"
#include "speaker_controls.h"

// Same panel, offset and QSPI pins as DragonRadar/ui/UiDeviceOwner.cpp.
constexpr unsigned W = 466, H = 466, BYTES = W * H * 2;
constexpr unsigned MaxTiles = ((W + 31) / 32) * ((H + 31) / 32);
constexpr unsigned MaxPayload = BYTES + MaxTiles * 8;
constexpr uint32_t DeflateFlag = 0x80000000;
constexpr uint32_t XorFlag = 0x40000000;
constexpr uint32_t MicArmFlag = 0x80000000;
constexpr uint16_t DiscoveryPort = 19749;
Arduino_ESP32QSPI bus(12, 38, 4, 5, 6, 7);
Arduino_CO5300 panel(&bus, GFX_NOT_DEFINED, 0, W, H, 6, 0, 0, 0);
WiFiServer server(19750);
WiFiClient client;
WiFiUDP discovery;
String discoveryMac, discoveryName;
IPAddress advertisedIP;
bool discoveryBound = false, mdnsOnline = false;
uint32_t lastDiscoverySetup = 0;
uint8_t pairingKey[32] = {};
bool paired = false, peerAuthenticated = false;
uint8_t *front = nullptr, *back = nullptr;
uint8_t *compressedPayload = nullptr, *tilePayload = nullptr;
tinfl_decompressor inflator;
uint32_t lastFrame = 0, frames = 0;
bool stale = true;
bool touchReady = false, radioReady = false;
constexpr unsigned selectedPage = HeadPage;
unsigned drawnPage = PageCount;
bool displayMatchesFront = false;
TouchDrvCST92xx touch;
String serialLine;
std::atomic<unsigned> wifiDisconnectReason{0};
uint16_t rectangles[MaxTiles][4];
uint16_t tilePixels[32*32];
uint32_t volumeNoticeAt = 0, volumeChangedAt = 0;
const char *volumeNotice = nullptr;
bool hudDirty = false, volumeUnsaved = false;
int batteryPercent = -1;
bool batteryCharging = false, batteryPresent = false, batteryDirty = true;
uint32_t lastBatteryPoll = 0;

uint16_t u16(const uint8_t *p) { return p[0] | (uint16_t(p[1]) << 8); }
uint32_t u32(const uint8_t *p) { return u16(p) | (uint32_t(u16(p + 2)) << 16); }
void put32(uint8_t *p, uint32_t n) { for (int i=0;i<4;i++) p[i]=n>>(8*i); }

bool readPowerRegister(uint8_t reg, uint8_t &value) {
  constexpr uint8_t Address = 0x34; // AXP2101, same registers as DragonRadar BoardRegisters.h.
  Wire.beginTransmission(Address);
  Wire.write(reg);
  if (Wire.endTransmission(false) || Wire.requestFrom(Address, uint8_t(1)) != 1) return false;
  value = Wire.read();
  return true;
}

void startBatteryGauge() {
  uint8_t control;
  if (readPowerRegister(0x18, control) && !(control & 0x08)) {
    Wire.beginTransmission(0x34);
    Wire.write(0x18);
    Wire.write(control | 0x08);
    if (Wire.endTransmission()) Serial.println("BATTERY_GAUGE_INIT_FAIL");
  }
}

void updateBatteryHud(bool force = false) {
  if (force || millis() - lastBatteryPoll >= 2500) {
    lastBatteryPoll = millis();
    uint8_t power, charge, percent;
    const bool present = readPowerRegister(0x00, power) && (power & 0x08);
    const bool charging = present && readPowerRegister(0x01, charge) && ((charge >> 5) & 3) == 1;
    const int level = present && readPowerRegister(0xa4, percent) && percent <= 100 ? percent : -1;
    batteryDirty |= level != batteryPercent || present != batteryPresent || charging != batteryCharging;
    batteryPercent = level;
    batteryPresent = present;
    batteryCharging = charging;
  }
  if (!batteryDirty) return;
  batteryDirty = false;
  panel.fillRect(314, 76, 83, 24, 0);
  const uint16_t color = batteryCharging ? 0x87e0 : batteryPercent < 0 ? 0x8c71 :
                         batteryPercent <= 15 ? 0xfc60 : 0xd69a;
  panel.drawRoundRect(318, 82, 20, 12, 2, color);
  panel.fillRect(338, 85, 2, 6, color);
  if (batteryPercent > 0) panel.fillRect(321, 85, (14 * batteryPercent + 99) / 100, 6, color);
  if (batteryCharging) {
    panel.drawFastVLine(326, 84, 8, 0x0000);
    panel.drawFastHLine(323, 87, 7, 0x0000);
  }
  char text[8];
  if (batteryPercent >= 0) snprintf(text, sizeof text, "%d%%", batteryPercent);
  else strcpy(text, "--%");
  panel.setTextColor(color);
  panel.setTextSize(2);
  panel.setCursor(344, 81);
  panel.print(text);
}

void indicateVolume(const char *notice) {
  volumeNotice = notice;
  volumeNoticeAt = millis();
  hudDirty = true;
}

void updateVolumeHud() {
  if (volumeNotice && millis() - volumeNoticeAt >= 1600) {
    volumeNotice = nullptr;
    hudDirty = true;
  }
  if (!hudDirty) return;
  hudDirty = false;
  // The head renderer leaves this upper area black. Never paint over the subtitles.
  panel.fillRect(W / 2 - 76, 76, 152, 26, 0);
  if (!volumeNotice) return;
  char text[18];
  snprintf(text, sizeof text, "%s %u%%", volumeNotice, unsigned(speakerVolume()) * 10);
  panel.setTextColor(0xffff);
  panel.setTextSize(2);
  panel.setCursor((W - strlen(text) * 12) / 2, 81);
  panel.print(text);
}

void changeVolume(int delta) {
  const uint8_t old = speakerVolume(), next = adjustVolume(old, delta);
  if (next != old) {
    setSpeakerVolume(next);
    volumeUnsaved = true;
    volumeChangedAt = millis();
  }
  indicateVolume(next ? "VOL" : "MUTE");
}

void testSpeaker() {
  if (!radioReady) indicateVolume("AUDIO OFF");
  else if (!speakerVolume()) indicateVolume("MUTE");
  else indicateVolume(requestSpeakerTest() ? "TEST" : "BUSY");
}

void pollTouch() {
  static uint32_t lastPoll = 0, lastContact = 0, contactStart = 0;
  static int16_t startX = 0, startY = 0, endX = 0, endY = 0;
  static bool tracking = false, moved = false, multiTouch = false;
  if (!touchReady || millis() - lastPoll < 12) return;
  lastPoll = millis();
  int16_t x[2], y[2]; // CST9217 supports two simultaneous contacts.
  auto count = touch.getPoint(x, y, 2);
  if (!touch.lastPointReadSucceeded()) {
    if (millis() - lastContact > 250) tracking = false;
    return;
  }
  if (!count) {
    if (tracking && millis() - lastContact <= 250) {
      switch (headGesture(endX - startX, endY - startY, lastContact - contactStart, moved, multiTouch)) {
        case HeadGesture::Louder: changeVolume(1); break;
        case HeadGesture::Quieter: changeVolume(-1); break;
        case HeadGesture::TestTone: testSpeaker(); break;
        case HeadGesture::Tap: toggleMicPause(); break;
        default: break;
      }
    }
    tracking = false;
    return;
  }
  lastContact = millis();
  if (!tracking) {
    startX = x[0];
    startY = y[0];
    contactStart = lastContact;
    tracking = true;
    moved = false;
    multiTouch = false;
  }
  endX = x[0];
  endY = y[0];
  multiTouch |= count > 1;
  moved |= abs(endX - startX) > 22 || abs(endY - startY) > 22;
}

bool readExact(uint8_t *p, size_t n) {
  uint32_t start=millis();
  while(n && client.connected() && millis()-start<2000) {
    pollTouch();
    int got=client.read(p,n);
    if(got>0) {p+=got;n-=got;} else delay(1);
  }
  return n==0;
}

void authenticatePeer() {
  peerAuthenticated = false;
  setMicArmed(false);
  uint8_t challenge[20] = {'C', 'H', 'L', '1'};
  uint8_t expected[32], received[32];
  esp_fill_random(challenge + 4, sizeof challenge - 4);
  const bool ok = paired && client.write(challenge, sizeof challenge) == sizeof challenge &&
       readExact(received, sizeof received) &&
       mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), pairingKey, sizeof pairingKey,
                      challenge, sizeof challenge, expected) == 0;
  uint8_t difference = 0;
  if (ok) for (size_t i = 0; i < sizeof received; ++i) difference |= expected[i] ^ received[i];
  uint8_t signedChallenge[24] = {'A','O','K','1'};
  memcpy(signedChallenge + 4, challenge, sizeof challenge);
  uint8_t answer[36] = {'A','O','K','1'};
  peerAuthenticated = ok && !difference &&
    mbedtls_md_hmac(mbedtls_md_info_from_type(MBEDTLS_MD_SHA256), pairingKey, sizeof pairingKey,
                   signedChallenge, sizeof signedChallenge, answer + 4) == 0;
  if (!peerAuthenticated || client.write(answer, sizeof answer) != sizeof answer) {
    peerAuthenticated = false;
    client.stop();
  }
}

bool pairOverUSB(const String &line) {
  constexpr unsigned PrefixSize = 5;
  uint8_t key[sizeof pairingKey];
  if (line.length() != PrefixSize + sizeof key * 2) return false;
  for (size_t i = 0; i < sizeof key; ++i) {
    const unsigned at = PrefixSize + i * 2;
    if (!isxdigit(static_cast<unsigned char>(line[at])) || !isxdigit(static_cast<unsigned char>(line[at + 1]))) return false;
    const char hex[] = {line[at], line[at + 1], '\0'};
    key[i] = strtoul(hex, nullptr, 16);
  }
  Preferences prefs;
  if (!prefs.begin("asurada-display", false)) return false;
  const bool saved = prefs.putBytes("head-key", key, sizeof key) == sizeof key;
  prefs.end();
  if (saved) {
    memcpy(pairingKey, key, sizeof key);
    paired = true;
    peerAuthenticated = false;
    setMicArmed(false);
    client.stop();
  }
  return saved;
}

void message(const char *a, const char *b) {
  panel.fillScreen(0);
  panel.setTextColor(0xA7E9); panel.setTextSize(3);
  panel.setCursor(105,195); panel.println(a);
  panel.setTextSize(2); panel.setCursor(75,240); panel.println(b);
}
void receiveFrame() {
  uint8_t h[20];
  if (!readExact(h, 4)) {client.stop();return;}
  if (!memcmp(h, "AUT1", 4)) { authenticatePeer(); return; }
  if (!readExact(h + 4, sizeof h - 4)) {client.stop();return;}
  bool paged = memcmp(h, "ASU2", 4) == 0;
  uint32_t page = 0;
  bool armMic = false;
  if (paged) {
    uint8_t field[4];
    if (!readExact(field, sizeof field)) {client.stop();return;}
    const uint32_t flags = u32(field);
    page = flags & ~MicArmFlag;
    armMic = flags & MicArmFlag;
    if (page >= PageCount) {client.stop();return;}
  } else if (memcmp(h, "ASU1", 4)) {client.stop();return;}
  uint32_t seq=u32(h+4), remaining=u32(h+8), expected=u32(h+12), count=u32(h+16);
  const bool compressed = paged && (count & DeflateFlag);
  const bool xorDelta = paged && (count & XorFlag);
  if (paged) count &= ~(DeflateFlag | XorFlag);
  if(count>MaxTiles || remaining>MaxPayload) {client.stop();return;}
  const uint8_t *position = nullptr;
  if (compressed) {
    if (!remaining || !readExact(compressedPayload, remaining)) {client.stop();return;}
    size_t inputBytes = remaining, outputBytes = MaxPayload;
    tinfl_init(&inflator);
    const auto status = tinfl_decompress(&inflator, compressedPayload, &inputBytes,
      tilePayload, tilePayload, &outputBytes, TINFL_FLAG_USING_NON_WRAPPING_OUTPUT_BUF);
    if (status != TINFL_STATUS_DONE || inputBytes != remaining) {client.stop();return;}
    remaining = outputBytes;
    position = tilePayload;
  }
  const auto readPayload = [&position](uint8_t *out, size_t length) {
    if (!position) return readExact(out, length);
    memcpy(out, position, length);
    position += length;
    return true;
  };
  memcpy(back,front,BYTES);
  for(uint32_t t=0;t<count;t++) {
    uint8_t tile[8];
    if(remaining<8 || !readPayload(tile,8)) {client.stop();return;}
    remaining-=8;
    unsigned x=u16(tile), y=u16(tile+2), w=u16(tile+4), height=u16(tile+6);
    if(!w || !height || w>32 || height>32 || x+w>W || y+height>H || w*height*2>remaining) {client.stop();return;}
    rectangles[t][0]=x;rectangles[t][1]=y;rectangles[t][2]=w;rectangles[t][3]=height;
    for(unsigned row=0;row<height;row++) {
      const size_t offset = ((y + row) * W + x) * 2;
      if(!readPayload(back + offset, w * 2)) {client.stop();return;}
      if (xorDelta) {
        for (unsigned i = 0; i < w * 2; ++i) back[offset + i] ^= front[offset + i];
      }
    }
    remaining-=w*height*2;
  }
  uint32_t actual=esp_rom_crc32_le(0,back,BYTES);
  if(remaining || actual!=expected) {Serial.println("FRAME_REJECT crc/length");client.stop();return;}
  setMicArmed(peerAuthenticated && armMic && paged && page == HeadPage);
  pollTouch();
  uint32_t start=millis();
  bool displayed = paged && page == selectedPage;
  if (displayed) {
    if(stale || !displayMatchesFront || drawnPage != page || count>100) {
      panel.draw16bitRGBBitmap(0,0,reinterpret_cast<uint16_t*>(back),W,H);
      if (volumeNotice) hudDirty = true;
      batteryDirty = true;
    } else {
      for(uint32_t t=0;t<count;t++) {
        unsigned x=rectangles[t][0],y=rectangles[t][1],w=rectangles[t][2],height=rectangles[t][3];
        for(unsigned row=0;row<height;row++) memcpy(tilePixels+row*w,back+((y+row)*W+x)*2,w*2);
        panel.draw16bitRGBBitmap(x,y,tilePixels,w,height);
        if (x < 397 && x + w > 314 && y < 100 && y + height > 76) batteryDirty = true;
      }
    }
    if (drawnPage != page) Serial.printf("PAGE drawn=%lu\n", (unsigned long)page);
    drawnPage = page;
    lastFrame=millis(); stale=false; frames++;
  }
  displayMatchesFront = displayed;
  std::swap(front,back);
  uint8_t ack[28] = {};
  memcpy(ack, paged ? "ACK2" : "ACK1", 4);
  put32(ack+4,seq);put32(ack+8,actual);put32(ack+12,millis()-start);
  if (paged) {
    put32(ack + 16, selectedPage);
    VoiceMeter meter = readVoiceMeter();
    ack[20] = meter.active;
    ack[21] = meter.level;
    memcpy(ack + 22, meter.bands, sizeof meter.bands);
    ack[26] = displayed | 0x80 | (micIsListening() << 1) | (micIsSpeaking() << 2) | (micPaused() << 3);
    ack[27] = 0x80 | (speakerVolume() << 3) | radioReady | (micReady() << 1) | (micRequested() << 2);
  }
  client.write(ack, paged ? sizeof ack : 16);
  if (displayed && frames%50==1) {
    Serial.printf("FRAME_OK seq=%lu page=%lu crc=%08lx draw_ms=%lu heap=%u\n",
                  (unsigned long)seq,(unsigned long)page,(unsigned long)actual,
                  (unsigned long)(millis()-start),ESP.getFreeHeap());
  }
}

void pollDiscovery() {
  const auto now = millis();
  if (now - lastDiscoverySetup >= 1000) {
    lastDiscoverySetup = now;
    IPAddress active = WiFi.localIP();
    if (!static_cast<uint32_t>(active)) active = WiFi.softAPIP();
    if (active != advertisedIP) {
      if (mdnsOnline) MDNS.end();
      mdnsOnline = false;
      advertisedIP = active;
    }
    if (!mdnsOnline && static_cast<uint32_t>(active)) {
      mdnsOnline = MDNS.begin(discoveryName.c_str());
      if (mdnsOnline) MDNS.addService("asurada-head", "tcp", 19750);
    }
    if (!discoveryBound) discoveryBound = discovery.begin(DiscoveryPort);
  }
  if (!discoveryBound) return;
  int bytes = discovery.parsePacket();
  if (!bytes) return;
  constexpr char Prefix[] = "ASURADA_HEAD_DISCOVER_V1 ";
  constexpr size_t NonceOffset = sizeof Prefix - 1;
  constexpr size_t NonceBytes = 16;
  char request[NonceOffset + NonceBytes + 1] = {};
  if (bytes != sizeof request - 1 ||
      discovery.read(reinterpret_cast<uint8_t *>(request), sizeof request - 1) != bytes ||
      memcmp(request, Prefix, NonceOffset)) {
    discovery.clear();
    return;
  }
  for (size_t i = NonceOffset; i < sizeof request - 1; ++i) {
    if (!isxdigit(static_cast<unsigned char>(request[i]))) return;
  }
  const IPAddress peer = discovery.remoteIP();
  const uint16_t port = discovery.remotePort();
  if (discovery.beginPacket(peer, port)) {
    discovery.printf("ASURADA_HEAD_V1 %s %s", request + NonceOffset, discoveryMac.c_str());
    discovery.endPacket();
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(46,OUTPUT);digitalWrite(46,LOW); // keep speaker amplifier muted
  pinMode(2,OUTPUT);digitalWrite(2,HIGH);delay(10);digitalWrite(2,LOW);delay(120);digitalWrite(2,HIGH);delay(120);
  if(!panel.begin(80000000)) {Serial.println("DISPLAY_FAILED");while(true)delay(1000);}
  panel.setBrightness(180);
  front=(uint8_t*)ps_calloc(1,BYTES); back=(uint8_t*)ps_malloc(BYTES);
  compressedPayload = static_cast<uint8_t *>(ps_malloc(MaxPayload));
  tilePayload = static_cast<uint8_t *>(ps_malloc(MaxPayload));
  if(!front || !back || !compressedPayload || !tilePayload) {
    message("MEMORY ERROR","PSRAM required");
    while(true)delay(1000);
  }
  Preferences p;p.begin("asurada-display",true);
  String ssid=p.getString("ssid"), pass=p.getString("pass");
  setSpeakerVolume(p.getUChar("vol-step", DefaultVolumeStep));
  paired = p.getBytesLength("head-key") == sizeof pairingKey &&
           p.getBytes("head-key", pairingKey, sizeof pairingKey) == sizeof pairingKey;
  p.end();
  WiFi.onEvent([](arduino_event_id_t, arduino_event_info_t info) {
    wifiDisconnectReason.store(info.wifi_sta_disconnected.reason);
  }, ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  WiFi.mode(WIFI_AP_STA);WiFi.setSleep(false);
  discoveryMac = WiFi.macAddress();
  discoveryMac.replace(":", "");
  discoveryMac.toLowerCase();
  discoveryName = "asurada-" + discoveryMac.substring(6);
  WiFi.softAP("Asurada-Display","Asurada19750");
  if(ssid.length()) WiFi.begin(ssid.c_str(),pass.c_str());
  server.begin();server.setNoDelay(true);
  Wire.begin(15, 14, 400000);
  touch.setPins(GFX_NOT_DEFINED, 11);
  for (int attempt = 0; attempt < 3 && !touchReady; ++attempt) {
    touchReady = touch.begin(Wire, CST92XX_SLAVE_ADDRESS, -1, -1);
    if (!touchReady) delay(80);
  }
  if (touchReady) {
    touch.setMaxCoordinates(W, H);
    touch.setMirrorXY(true, true);
    pinMode(11, INPUT_PULLUP);
  }
  radioReady = startRadio();
  startBatteryGauge();
  panel.fillScreen(0);
  updateBatteryHud(true);
  Serial.printf("ASURADA_HEAD CO5300 466x466 TCP19750/19751 touch=%d audio=%d mic=%d\n",
                touchReady, radioReady, micReady());
}
void loop() {
  // Provision without embedding credentials in source. Command: WIFI<TAB>ssid<TAB>password<NEWLINE>
  while(Serial.available()) {
    char c=Serial.read();
    if(c=='\n') {
      if(serialLine.startsWith("WIFI\t")) {
        int split=serialLine.indexOf('\t',5);
        if(split>5) {
          String ssid=serialLine.substring(5,split),pass=serialLine.substring(split+1);
          Preferences p;p.begin("asurada-display",false);p.putString("ssid",ssid);p.putString("pass",pass);p.end();
          WiFi.disconnect(false, false);
          wifiDisconnectReason.store(0);
          WiFi.begin(ssid.c_str(),pass.c_str());Serial.println("WIFI_CONFIGURED");
        }
      }
      if(serialLine=="STATUS") Serial.printf(
        "STATUS ip=%s frames=%lu stale=%d page=%u drawn=%u touch=%d audio=%d mic=%d volume=%u clips=%lu wifi_status=%d wifi_reason=%u battery=%d charging=%d\n",
        WiFi.localIP().toString().c_str(), (unsigned long)frames, stale, selectedPage, drawnPage,
        touchReady, radioReady, micReady(), unsigned(speakerVolume()) * 10,
        (unsigned long)playedClips(), WiFi.status(), wifiDisconnectReason.load(), batteryPercent, batteryCharging);
      if (serialLine == "TONE") testSpeaker();
      if (serialLine.startsWith("PAIR\t")) Serial.println(pairOverUSB(serialLine) ? "PAIRED" : "PAIR_FAILED");
      if (serialLine == "WIFI_SCAN" && WiFi.status() != WL_CONNECTED) {
        Preferences p;
        p.begin("asurada-display", true);
        String ssid = p.getString("ssid"), pass = p.getString("pass");
        p.end();
        WiFi.setAutoReconnect(false);
        WiFi.disconnect(false, false);
        int found = WiFi.scanNetworks(false, false, false, 180);
        unsigned matches = 0;
        for (int i = 0; i < found; ++i) {
          if (WiFi.SSID(i) != ssid) continue;
          ++matches;
          Serial.printf("WIFI_MATCH channel=%d rssi=%d auth=%d\n",
                        WiFi.channel(i), WiFi.RSSI(i), WiFi.encryptionType(i));
        }
        Serial.printf("WIFI_SCAN_DONE found=%d matches=%u\n", found, matches);
        WiFi.scanDelete();
        WiFi.setAutoReconnect(true);
        if (ssid.length()) WiFi.begin(ssid.c_str(), pass.c_str());
      }
      serialLine="";
    } else if(c!='\r') { if(serialLine.length()<180)serialLine+=c;else serialLine=""; }
  }
  pollTouch();
  pollDiscovery();
  if(!client.connected()) {
    peerAuthenticated = false;
    setDisplayPeer(IPAddress());
    client=server.accept();
    if(client) {
      client.setNoDelay(true);
      memset(front,0,BYTES);
      displayMatchesFront = false;
      setDisplayPeer(client.remoteIP());
    }
  }
  if(client && client.available()) receiveFrame();
  updateVolumeHud();
  updateBatteryHud();
  if (volumeUnsaved && millis() - volumeChangedAt >= 1500 && !readVoiceMeter().active) {
    Preferences p;
    const bool opened = p.begin("asurada-display", false);
    if (!opened || !p.putUChar("vol-step", speakerVolume())) Serial.println("VOLUME_SAVE_FAIL");
    if (opened) p.end();
    volumeUnsaved = false;
  }
  if(!stale && millis()-lastFrame>2500) stale=true; // Keep the last mechanical head on screen.
  delay(1);
}
