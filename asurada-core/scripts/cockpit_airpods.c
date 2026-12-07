#include <CoreAudio/CoreAudio.h>
#include <CoreFoundation/CoreFoundation.h>
#include <math.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static float *samples;

static _Atomic UInt64 sent;
static _Atomic int invalid;
static OSStatus property(AudioObjectID id, AudioObjectPropertySelector sel,
                         AudioObjectPropertyScope scope, void *out,
                         UInt32 size) {
  AudioObjectPropertyAddress addr = {sel, scope,
                                     kAudioObjectPropertyElementMain};
  return AudioObjectGetPropertyData(id, &addr, 0, NULL, &size, out);
}
static int use_builtin_speaker(void) {
  CFPropertyListRef pref = CFPreferencesCopyAppValue(CFSTR("CockpitAudioOutput"),
                                                      CFSTR("com.asurada.voice"));
  int builtin = pref && CFEqual(pref, CFSTR("builtin"));
  if (pref) CFRelease(pref);
  return builtin;
}
static AudioDeviceID selected_output(double *rate, int builtin) {
  AudioDeviceID dev = 0;
  UInt32 transport = 0, live = 0;
  CFStringRef name = NULL;
  char label[512] = {0};
  if (property(kAudioObjectSystemObject,
               kAudioHardwarePropertyDefaultOutputDevice,
               kAudioObjectPropertyScopeGlobal, &dev, sizeof(dev)) ||
      !dev)
    return 0;
  if (property(dev, kAudioDevicePropertyTransportType,
               kAudioObjectPropertyScopeGlobal, &transport,
               sizeof(transport)) ||
      transport != (builtin ? kAudioDeviceTransportTypeBuiltIn : kAudioDeviceTransportTypeBluetooth))
    return 0;
  if (property(dev, builtin ? kAudioDevicePropertyDeviceUID : kAudioObjectPropertyName,
               kAudioObjectPropertyScopeGlobal,
               &name, sizeof(name)) ||
      !name)
    return 0;
  CFStringGetCString(name, label, sizeof(label), kCFStringEncodingUTF8);
  CFRelease(name);
  if (builtin ? strcmp(label, "BuiltInSpeakerDevice") != 0 : !strstr(label, "AirPods"))
    return 0;
  if (property(dev, kAudioDevicePropertyDeviceIsAlive,
               kAudioObjectPropertyScopeGlobal, &live, sizeof(live)) ||
      !live)
    return 0;
  if (property(dev, kAudioDevicePropertyNominalSampleRate,
               kAudioObjectPropertyScopeGlobal, rate, sizeof(*rate)))
    return 0;
  return dev;
}
#include <CoreAudio/HostTime.h>
#include <pthread.h>
#include <time.h>
static UInt64 capacity;
static _Atomic UInt64 available, first_ns, last_voice_ns, end_ns, gaps;
static _Atomic int sealed;
static double hz;
// Only the device callback updates these after AudioDeviceStart.
static UInt64 preroll, ramp, attack_left;
static int buffering = 1;
static UInt64 host_ns(void) {
  return AudioConvertHostTimeToNanos(AudioGetCurrentHostTime());
}
static double wall_ms(void) {
  struct timespec t;
  clock_gettime(CLOCK_REALTIME, &t);
  return t.tv_sec * 1000.0 + t.tv_nsec / 1e6;
}
static void *read_stream(void *unused) {
  while (1) {
    UInt64 n = atomic_load(&available);
    if (capacity - n < 1024) {
      atomic_store(&invalid, 1);
      break;
    }
    size_t add = fread(samples + n, sizeof(float), 1024, stdin);
    if (add) {
      for (size_t i = 0; i < add; i++)
        if (!isfinite(samples[n + i]) || fabsf(samples[n + i]) > 0.36f) {
          atomic_store(&invalid, 1);
          break;
        }
      atomic_store(&available, n + add);
    }
    if (ferror(stdin)) {
      atomic_store(&invalid, 1);
      break;
    }
    if (feof(stdin))
      break;
  }
  atomic_store(&sealed, 1);
  return NULL;
}
// One producer (the audio callback) and one consumer (the control thread).
// Keep all filtering, I/O and JSON formatting outside the realtime callback.
typedef struct {
  UInt64 start, count, host;
} MeterBlock;
enum { meter_capacity = 512 };
static MeterBlock meter_blocks[meter_capacity];
static _Atomic UInt64 meter_read, meter_write;

static void publish_due_meters(UInt64 latency, double offset) {
  static UInt64 last_update;
  UInt64 index = atomic_load(&meter_read);
  while (index < atomic_load(&meter_write)) {
    MeterBlock block = meter_blocks[index % meter_capacity];
    UInt64 due = block.host + latency;
    if (due > host_ns())
      break;
    atomic_store(&meter_read, ++index);
    if (due < last_update + 25000000)
      continue;
    last_update = due;
    double low[3] = {0}, energy[4] = {0}, sum = 0;
    for (UInt64 i = 0; i < block.count; ++i) {
      double x = samples[block.start + i] / .32;
      sum += x * x;
      low[0] += .11 * (x - low[0]);
      low[1] += .26 * (x - low[1]);
      low[2] += .50 * (x - low[2]);
      double bands[] = {low[0], low[1] - low[0], low[2] - low[1], x - low[2]};
      for (int k = 0; k < 4; k++)
        energy[k] += bands[k] * bands[k];
    }
    for (int k = 0; k < 4; k++)
      energy[k] = fmin(1, 13 * sqrt(energy[k] / block.count));
    printf(
        "{\"meter_ms\":%.3f,\"level\":%.3f,\"bands\":[%.3f,%.3f,%.3f,%.3f]}\n",
        offset + due / 1e6,
        fmin(1, fmax(0, (sqrt(sum / block.count) - .008) * 7)), energy[0],
        energy[1], energy[2], energy[3]);
    fflush(stdout);
  }
}

static float edge_gain(UInt64 i, UInt64 take, int draining) {
  double gain = i < attack_left ? (ramp - attack_left + i) / (double)ramp : 1;
  if (draining && take - i <= ramp)
    gain = fmin(gain, (take - i - 1) / (double)ramp);
  return (float)gain;
}

static OSStatus render(AudioObjectID dev, const AudioTimeStamp *now,
                       const AudioBufferList *in, const AudioTimeStamp *inTime,
                       AudioBufferList *out, const AudioTimeStamp *at,
                       void *context) {
  if (!out)
    return noErr;
  int finished = atomic_load(&sealed);
  UInt64 start = atomic_load(&sent), queued = atomic_load(&available) - start;
  if (buffering && (queued >= preroll || finished)) {
    buffering = 0;
    attack_left = ramp;
  }
  UInt64 take = 0;
  int draining = 0;
  UInt32 frame = 0;
  for (UInt32 b = 0; b < out->mNumberBuffers; b++) {
    AudioBuffer *o = &out->mBuffers[b];
    if (!o->mData || !o->mNumberChannels)
      continue;
    memset(o->mData, 0, o->mDataByteSize);
    UInt32 n = o->mDataByteSize / (4 * o->mNumberChannels);
    if ((frame && frame != n) || !at ||
        !(at->mFlags & kAudioTimeStampHostTimeValid)) {
      atomic_store(&invalid, 1);
      return noErr;
    }
    frame = n;
    float *v = o->mData;
    take = buffering ? 0 : (queued < n ? queued : n);
    draining = queued <= n;
    for (UInt32 i = 0; i < take; i++) {
      float sample = samples[start + i] * edge_gain(i, take, draining);
      for (UInt32 c = 0; c < o->mNumberChannels; c++)
        v[i * o->mNumberChannels + c] = sample;
    }
  }
  if (start > 0 && take < frame && !finished)
    atomic_fetch_add(&gaps, frame - take);
  if (take) {
    UInt64 base = AudioConvertHostTimeToNanos(at->mHostTime);
    UInt64 index = atomic_load(&meter_write);
    if (index - atomic_load(&meter_read) < meter_capacity) {
      meter_blocks[index % meter_capacity] = (MeterBlock){start, take, base};
      atomic_store(&meter_write, index + 1);
    }
    UInt64 first = 0, last = 0;
    for (UInt64 i = 0; i < take; i++)
      if (fabsf(samples[start + i] * edge_gain(i, take, draining)) > .0032f) {
        UInt64 t = base + llround(i * 1e9 / hz);
        if (!first)
          first = t;
        last = t;
      }
    if (first && !atomic_load(&first_ns))
      atomic_store(&first_ns, first);
    if (last)
      atomic_store(&last_voice_ns, last);
    atomic_store(&end_ns, base + llround(take * 1e9 / hz));
    atomic_store(&sent, start + take);
    attack_left = take >= attack_left ? 0 : attack_left - take;
    if (draining && !finished)
      buffering = 1;
  }
  return noErr;
}
int main(int argc, char **argv) {
  double rate = 0;
  int builtin = use_builtin_speaker();
  AudioDeviceID dev = selected_output(&rate, builtin);
  if (!dev) {
    fprintf(stderr, "请将系统声音输出切换到%s。\n", builtin ? "Mac 内置扬声器" : "AirPods");
    return 2;
  }
  AudioStreamBasicDescription fmt = {0};
  AudioStreamID streams[16];
  UInt32 bytes = sizeof(streams), devlat = 0, streamlat = 0;
  AudioObjectPropertyAddress addr = {kAudioDevicePropertyStreams,
                                     kAudioDevicePropertyScopeOutput,
                                     kAudioObjectPropertyElementMain};
  if (property(dev, kAudioDevicePropertyStreamFormat,
               kAudioDevicePropertyScopeOutput, &fmt, sizeof(fmt)) ||
      fmt.mFormatID != kAudioFormatLinearPCM ||
      !(fmt.mFormatFlags & kAudioFormatFlagIsFloat) ||
      fmt.mBitsPerChannel != 32 || fabs(fmt.mSampleRate - rate) > .01)
    return 4;
  if (AudioObjectGetPropertyData(dev, &addr, 0, NULL, &bytes, streams) ||
      bytes != sizeof(AudioStreamID) ||
      property(dev, kAudioDevicePropertyLatency,
               kAudioDevicePropertyScopeOutput, &devlat, sizeof(devlat)) ||
      property(streams[0], kAudioStreamPropertyLatency,
               kAudioObjectPropertyScopeGlobal, &streamlat, sizeof(streamlat)))
    return 5;
  if (argc == 1) {
    printf("%u %.0f\n", dev, rate);
    return 0;
  }
  if (argc != 3 || dev != strtoul(argv[1], 0, 10) ||
      fabs(rate - atof(argv[2])) > .01)
    return 3;
  hz = rate;
  preroll = (UInt64)ceil(rate * .12);
  ramp = (UInt64)ceil(rate * .003);
  capacity = (UInt64)(rate * 120);
  samples = calloc(capacity, sizeof(float));
  if (!samples)
    return 6;
  pthread_t reader;
  if (pthread_create(&reader, NULL, read_stream, NULL))
    return 7;
  // Let the previous microphone route settle during inference. Start this
  // pinned output only once real PCM is ready; short final clips can drain.
  for (int i = 0; atomic_load(&available) < preroll && !atomic_load(&sealed); i++) {
    if (i >= 7000 || atomic_load(&invalid))
      return 8;
    usleep(5000);
  }
  if (!atomic_load(&available))
    return 8;
  double offset = wall_ms() - host_ns() / 1e6,
         dsp_ms = (devlat + streamlat) * 1000.0 / rate;
  AudioDeviceIOProcID proc = NULL;
  double check = 0;
  if (AudioDeviceCreateIOProcID(dev, render, NULL, &proc))
    return 9;
  if (selected_output(&check, builtin) != dev || fabs(check - rate) > .01 ||
      AudioDeviceStart(dev, proc))
    return 10;
  int ok = 0, notified = 0;
  for (int i = 0; i < 30000; i++) {
    if (atomic_load(&sealed) && !atomic_load(&available))
      break;
    if (atomic_load(&invalid) ||
        (i % 10 == 0 && (selected_output(&check, builtin) != dev || fabs(check - rate) > .01)))
      break;
    UInt64 first = atomic_load(&first_ns);
    publish_due_meters((UInt64)(dsp_ms * 1e6), offset);
    if (first && !notified && host_ns() >= first + (UInt64)(dsp_ms * 1e6)) {
      printf("{\"first_presentation_ms\":%.3f}\n",
             offset + first / 1e6 + dsp_ms);
      fflush(stdout);
      notified = 1;
    }
    if (atomic_load(&sealed) && atomic_load(&sent) == atomic_load(&available) &&
        atomic_load(&first_ns) &&
        host_ns() >= atomic_load(&end_ns) + (UInt64)(dsp_ms * 1e6)) {
      ok = 1;
      break;
    }
    usleep(5000);
  }
  AudioDeviceStop(dev, proc);
  AudioDeviceDestroyIOProcID(dev, proc);
  if (!ok)
    return 11;
  pthread_join(reader, NULL);
  printf(
      "{\"device_id\":%u,\"rate\":%.0f,\"device_latency_frames\":%u,\"stream_"
      "latency_frames\":%u,\"reported_latency_ms\":%.3f,\"first_hal_ms\":%.3f,"
      "\"first_presentation_ms\":%.3f,\"last_voiced_presentation_ms\":%.3f,"
      "\"end_presentation_ms\":%.3f,\"drain_ack_ms\":%.3f,\"sent_frames\":%llu,"
      "\"input_frames\":%llu,\"underrun_frames\":%llu}\n",
      dev, rate, devlat, streamlat, dsp_ms,
      offset + atomic_load(&first_ns) / 1e6,
      offset + atomic_load(&first_ns) / 1e6 + dsp_ms,
      offset + atomic_load(&last_voice_ns) / 1e6 + dsp_ms,
      offset + atomic_load(&end_ns) / 1e6 + dsp_ms, wall_ms(),
      (unsigned long long)atomic_load(&sent),
      (unsigned long long)atomic_load(&available),
      (unsigned long long)atomic_load(&gaps));
  return 0;
}
