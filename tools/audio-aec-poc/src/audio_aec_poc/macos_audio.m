// macOS 14.2+. Only the selected microphone goes into clean-mic. The private tap
// is the reverse stream of the APM and never changes the user's playback route.
#import <AVFoundation/AVFoundation.h>
#import <CoreAudio/CoreAudio.h>
#import <CoreAudio/AudioHardwareTapping.h>
#import <CoreAudio/CATapDescription.h>
#import <Foundation/Foundation.h>
#include <stdatomic.h>

static AudioObjectPropertyAddress address(AudioObjectPropertySelector selector) {
    return (AudioObjectPropertyAddress){selector, kAudioObjectPropertyScopeGlobal,
                                       kAudioObjectPropertyElementMain};
}

static UInt32 number(AudioObjectID id, AudioObjectPropertySelector selector) {
    AudioObjectPropertyAddress property = address(selector);
    UInt32 value = 0, size = sizeof(value);
    return AudioObjectGetPropertyData(id, &property, 0, NULL, &size, &value) == noErr ? value : 0;
}

static NSString *stringValue(AudioObjectID object, AudioObjectPropertySelector selector) {
    AudioObjectPropertyAddress property = address(selector);
    CFStringRef value = NULL;
    UInt32 size = sizeof(value);
    if (AudioObjectGetPropertyData(object, &property, 0, NULL, &size, &value)) return nil;
    return CFBridgingRelease(value);
}

static AudioDeviceID deviceWithUID(NSString *uid) {
    AudioObjectPropertyAddress property = address(kAudioHardwarePropertyTranslateUIDToDevice);
    CFStringRef key = (__bridge CFStringRef)uid;
    AudioDeviceID device = 0;
    UInt32 size = sizeof(device);
    if (AudioObjectGetPropertyData(kAudioObjectSystemObject, &property, sizeof(key), &key,
                                   &size, &device)) return 0;
    return device;
}

static Float64 sampleRate(AudioDeviceID device) {
    AudioObjectPropertyAddress property = address(kAudioDevicePropertyNominalSampleRate);
    Float64 rate = 0;
    UInt32 size = sizeof(rate);
    return AudioObjectGetPropertyData(device, &property, 0, NULL, &size, &rate) == noErr ? rate : 0;
}

static UInt32 countStreams(AudioDeviceID device, AudioObjectPropertyScope scope) {
    AudioObjectPropertyAddress property = address(kAudioDevicePropertyStreams);
    property.mScope = scope;
    UInt32 size = 0;
    if (AudioObjectGetPropertyDataSize(device, &property, 0, NULL, &size)) return 0;
    return size / sizeof(AudioStreamID);
}

// This function does not open devices or request authorisation, including for Bluetooth devices.
char *nm_devices(void) {
    @autoreleasepool {
        AudioObjectPropertyAddress property = address(kAudioHardwarePropertyDevices);
        UInt32 size = 0;
        if (AudioObjectGetPropertyDataSize(kAudioObjectSystemObject, &property, 0, NULL, &size)) return NULL;
        NSMutableData *data = [NSMutableData dataWithLength:size];
        AudioDeviceID *ids = data.mutableBytes;
        if (size && AudioObjectGetPropertyData(kAudioObjectSystemObject, &property, 0, NULL, &size, ids))
            return NULL;

        AudioDeviceID mic = number(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultInputDevice);
        AudioDeviceID speaker = number(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultOutputDevice);
        NSMutableArray *devices = [NSMutableArray array];
        for (size_t i = 0; i < size / sizeof(*ids); ++i) {
            AudioDeviceID device = ids[i];
            if (!number(device, kAudioDevicePropertyDeviceIsAlive)) continue;
            UInt32 inputs = countStreams(device, kAudioObjectPropertyScopeInput);
            UInt32 outputs = countStreams(device, kAudioObjectPropertyScopeOutput);
            if (!inputs && !outputs) continue;
            NSString *uid = stringValue(device, kAudioDevicePropertyDeviceUID);
            NSString *name = stringValue(device, kAudioObjectPropertyName);
            if (!uid.length || !name.length) continue;
            [devices addObject:@{@"id": uid, @"name": name,
                                @"inputs": @(inputs), @"outputs": @(outputs),
                                @"default_input": @(device == mic), @"default_output": @(device == speaker)}];
        }
        NSData *json = [NSJSONSerialization dataWithJSONObject:devices options:0 error:nil];
        return json ? strndup(json.bytes, json.length) : NULL;
    }
}

void nm_free(void *data) { free(data); }

// 0 means the user has not yet decided. Only nm_open may request microphone access.
int nm_mic_permission(void) {
    @autoreleasepool {
        switch ([AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio]) {
            case AVAuthorizationStatusAuthorized: return 1;
            case AVAuthorizationStatusNotDetermined: return 0;
            default: return -1;
        }
    }
}

static bool microphoneAllowed(void) {
    int permission = nm_mic_permission();
    if (permission) return permission > 0;
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio completionHandler:^(BOOL granted) {
        (void)granted;
        dispatch_semaphore_signal(done);
    }];
    dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 20 * NSEC_PER_SEC));
    return nm_mic_permission() == 1;
}

enum { capacity = 32768, invalidLayout = -2, readTimeout = -3 };
typedef struct { float reference, mic; } SamplePair;

@interface NMCapture : NSObject {
@public
    AudioDeviceID mic, speaker, aggregate, defaultInput, defaultOutput;
    AudioObjectID tap;
    AudioDeviceIOProcID proc;
    UInt32 micBuffers, referenceBuffers;
    Float64 rate;
    dispatch_semaphore_t ready;
    _Atomic uint64_t written, read;
    _Atomic bool waiting, invalid;
    SamplePair samples[capacity];
}
@end

@implementation NMCapture
- (instancetype)init {
    if ((self = [super init])) {
        ready = dispatch_semaphore_create(0);
        defaultInput = number(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultInputDevice);
        defaultOutput = number(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultOutputDevice);
    }
    return self;
}

- (void)dealloc {
    AudioDeviceID device = aggregate ?: mic;
    if (proc) {
        AudioDeviceStop(device, proc);
        AudioDeviceDestroyIOProcID(device, proc);
    }
    if (aggregate) AudioHardwareDestroyAggregateDevice(aggregate);
    if (tap) AudioHardwareDestroyProcessTap(tap);
}
@end

static inline float mono(const AudioBuffer *buffer, UInt32 i) {
    const float *channels = (const float *)buffer->mData + i * buffer->mNumberChannels;
    float sum = channels[0];
    for (UInt32 j = 1; j < buffer->mNumberChannels; ++j) sum += channels[j];
    return sum / buffer->mNumberChannels;
}

// Exactly one producer (HAL) and one reader (sidecar). No Python, allocation, locks,
// I/O, device queries or waits on the real-time thread. A slow consumer drops pairs together.
static OSStatus nm_io(AudioDeviceID device, const AudioTimeStamp *now,
                      const AudioBufferList *input, const AudioTimeStamp *inputTime,
                      AudioBufferList *output, const AudioTimeStamp *outputTime, void *context) {
    (void)device; (void)now; (void)inputTime; (void)output; (void)outputTime;
    __unsafe_unretained NMCapture *capture = (__bridge NMCapture *)context;
    UInt32 n = capture->micBuffers;
    UInt32 references = capture->referenceBuffers;
    if (!input || !n || input->mNumberBuffers != n + references) goto failed;
    UInt32 frames = UINT32_MAX;
    for (UInt32 b = 0; b < input->mNumberBuffers; ++b) {
        const AudioBuffer *buffer = &input->mBuffers[b];
        // HAL represents a disabled stream with NULL data. A missing reference is
        // silent, but the selected microphone must always be readable.
        if (b >= n && !buffer->mData) continue;
        if (!buffer->mNumberChannels || !buffer->mData) goto failed;
        UInt32 length = buffer->mDataByteSize / sizeof(float) / buffer->mNumberChannels;
        if (b && frames != length) goto failed;
        frames = length;
    }
    uint64_t start = capture->written;
    if (start + frames - capture->read > capacity) return noErr;
    for (UInt32 i = 0; i < frames; ++i) {
        float microphone = 0;
        for (UInt32 b = 0; b < n; ++b) microphone += mono(&input->mBuffers[b], i);
        float reference = 0;
        for (UInt32 b = n; b < n + references; ++b) {
            if (input->mBuffers[b].mData) reference += mono(&input->mBuffers[b], i);
        }
        if (references > 1) reference /= references;
        capture->samples[(start + i) % capacity] = (SamplePair){reference, microphone / n};
    }
    capture->written = start + frames;
    if (atomic_exchange(&capture->waiting, false)) dispatch_semaphore_signal(capture->ready);
    return noErr;
failed:
    capture->invalid = true;
    if (atomic_exchange(&capture->waiting, false)) dispatch_semaphore_signal(capture->ready);
    return noErr;
}

// All HAL client streams must be native Float32 PCM before the callback can read them.
static bool checkInputFormat(AudioDeviceID device, UInt32 micStreams, NMCapture *capture) {
    UInt32 expected = micStreams + (capture->tap ? 1 : 0);
    AudioObjectPropertyAddress property = address(kAudioDevicePropertyStreams);
    property.mScope = kAudioObjectPropertyScopeInput;
    UInt32 size = 0;
    if (AudioObjectGetPropertyDataSize(device, &property, 0, NULL, &size) ||
        !expected || size != expected * sizeof(AudioStreamID)) return false;
    NSMutableData *data = [NSMutableData dataWithLength:size];
    AudioStreamID *streams = data.mutableBytes;
    if (AudioObjectGetPropertyData(device, &property, 0, NULL, &size, streams) ||
        size != expected * sizeof(AudioStreamID)) return false;
    property = address(kAudioStreamPropertyVirtualFormat);
    for (UInt32 i = 0; i < expected; ++i) {
        AudioStreamBasicDescription format = {0};
        size = sizeof(format);
        if (AudioObjectGetPropertyData(streams[i], &property, 0, NULL, &size, &format) ||
            format.mFormatID != kAudioFormatLinearPCM || !(format.mFormatFlags & kAudioFormatFlagIsFloat) ||
            format.mBitsPerChannel != 32 || !format.mChannelsPerFrame) return false;
        UInt32 buffers = (format.mFormatFlags & kAudioFormatFlagIsNonInterleaved)
            ? format.mChannelsPerFrame : 1;
        if (i < micStreams) capture->micBuffers += buffers;
        else capture->referenceBuffers += buffers;
    }
    return true;
}

static OSStatus attachTap(NMCapture *capture, NSString *micUID, NSString *speakerUID) {
    CATapDescription *description = [[CATapDescription alloc]
        initExcludingProcesses:@[] andDeviceUID:speakerUID withStream:0];
    description.name = @"NearMate echo reference";
    description.privateTap = YES;
    description.muteBehavior = CATapUnmuted;
    OSStatus status = AudioHardwareCreateProcessTap(description, &capture->tap);
    if (status) return status;
    NSString *tapUID = stringValue(capture->tap, kAudioTapPropertyUID);
    if (!tapUID.length) return kAudioHardwareBadObjectError;
    // Place microphone streams first. HAL resamples the tap onto the mic clock and
    // compensates for drift. Do not wait for the first speaker sound before recording.
    NSDictionary *composition = @{
        @kAudioAggregateDeviceNameKey: @"NearMate voice input",
        @kAudioAggregateDeviceUIDKey: NSUUID.UUID.UUIDString,
        @kAudioAggregateDeviceIsPrivateKey: @YES,
        @kAudioAggregateDeviceTapAutoStartKey: @NO,
        @kAudioAggregateDeviceMainSubDeviceKey: micUID,
        @kAudioAggregateDeviceSubDeviceListKey: @[@{@kAudioSubDeviceUIDKey: micUID}],
        @kAudioAggregateDeviceTapListKey: @[@{@kAudioSubTapUIDKey: tapUID,
                                              @kAudioSubTapDriftCompensationKey: @YES}],
    };
    return AudioHardwareCreateAggregateDevice((__bridge CFDictionaryRef)composition, &capture->aggregate);
}

void *nm_open(const char *mic, const char *speaker, double *rate, int *status) {
    @autoreleasepool {
        NMCapture *capture = [NMCapture new];
        NSString *micUID = [NSString stringWithUTF8String:mic];
        capture->mic = deviceWithUID(micUID);
        *status = kAudioHardwareBadDeviceError;
        if (!capture->mic) return NULL;
        UInt32 micStreams = countStreams(capture->mic, kAudioObjectPropertyScopeInput);
        if (!micStreams) return NULL;
        if (!microphoneAllowed()) {
            *status = -1;
            return NULL;
        }
        if (speaker) {
            NSString *speakerUID = [NSString stringWithUTF8String:speaker];
            capture->speaker = deviceWithUID(speakerUID);
            if (!capture->speaker) return NULL;
            *status = attachTap(capture, micUID, speakerUID);
            if (*status) return NULL;
        }
        AudioDeviceID device = capture->aggregate ?: capture->mic;
        *rate = capture->rate = sampleRate(device);
        if (!(*rate >= 8000 && *rate <= 384000) ||
            !checkInputFormat(device, micStreams, capture)) {
            *status = kAudioDeviceUnsupportedFormatError;
            return NULL;
        }
        *status = AudioDeviceCreateIOProcID(device, nm_io, (__bridge void *)capture, &capture->proc);
        if (!*status) *status = AudioDeviceStart(device, capture->proc);
        if (*status) return NULL;
        return (__bridge_retained void *)capture;
    }
}

int nm_read(void *context, float *output, UInt32 frames) {
    __unsafe_unretained NMCapture *capture = (__bridge NMCapture *)context;
    if (!frames || frames > capacity) return invalidLayout;
    uint64_t start = capture->read;
    dispatch_time_t deadline = dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC);
    while (capture->written - start < frames) {
        if (capture->invalid) return invalidLayout;
        capture->waiting = true;
        if (capture->written - start >= frames || capture->invalid) {
            capture->waiting = false;
            break;
        }
        if (dispatch_semaphore_wait(capture->ready, deadline)) return readTimeout;
    }
    if (capture->invalid) return invalidLayout;
    uint64_t end = capture->written;
    if (end - start > capture->rate / 8) start = end - frames;
    UInt32 first = MIN(frames, capacity - start % capacity);
    memcpy(output, &capture->samples[start % capacity], first * sizeof(SamplePair));
    if (first != frames) memcpy(output + first * 2, capture->samples, (frames - first) * sizeof(SamplePair));
    capture->read = start + frames;
    return 0;
}

bool nm_route_changed(void *context, bool followDefault) {
    __unsafe_unretained NMCapture *capture = (__bridge NMCapture *)context;
    if (!number(capture->mic, kAudioDevicePropertyDeviceIsAlive) ||
        (capture->speaker && !number(capture->speaker, kAudioDevicePropertyDeviceIsAlive)) ||
        capture->rate != sampleRate(capture->aggregate ?: capture->mic)) return true;
    // Compare the system defaults to their previous values, not to an active backup mic.
    return followDefault &&
        (capture->defaultInput != number(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultInputDevice) ||
         capture->defaultOutput != number(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultOutputDevice));
}

void nm_close(void *context) {
    @autoreleasepool {
        NMCapture *capture = (__bridge_transfer NMCapture *)context;
        (void)capture;
    }
}
