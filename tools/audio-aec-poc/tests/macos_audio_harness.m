// Feed the production Core Audio callback synthetic HAL buffers. No AudioDeviceStart.
#import "../src/audio_aec_poc/macos_audio.m"
#include <assert.h>

int main(void) {
    @autoreleasepool {
        // A usable backup must not be torn down every second just because it isn't the
        // default. Query device metadata only, without starting or requesting access.
        AudioDeviceID primary = number(kAudioObjectSystemObject, kAudioHardwarePropertyDefaultInputDevice);
        char *snapshot = nm_devices();
        assert(snapshot);
        NSArray *devices = [NSJSONSerialization JSONObjectWithData:
            [NSData dataWithBytes:snapshot length:strlen(snapshot)] options:0 error:nil];
        nm_free(snapshot);
        for (NSDictionary *device in devices) {
            if (![device[@"inputs"] unsignedIntValue]) continue;
            AudioDeviceID alternative = deviceWithUID(device[@"id"]);
            if (!alternative || alternative == primary) continue;
            NMCapture *backup = [NMCapture new];
            backup->mic = alternative;
            backup->rate = sampleRate(alternative);
            assert(!nm_route_changed((__bridge void *)backup, true));
            break;
        }

        NMCapture *capture = [NMCapture new];
        capture->micBuffers = 1;
        capture->referenceBuffers = 1;
        capture->rate = 48000;
        void *userData = (__bridge void *)capture;
        float microphone[256], playback[256 * 2];
        struct { UInt32 count; AudioBuffer buffers[2]; } data = {
            2, {{1, sizeof(microphone), microphone}, {2, sizeof(playback), playback}}
        };
        float output[480][2];
        // 256-sample hardware buffers do not evenly divide the 480-sample APM block.
        for (int iteration = 0; iteration < 100; ++iteration) {
            for (int block = 0; block < 15; ++block) {
                for (int i = 0; i < 256; ++i) {
                    float x = (float)(block * 256 + i) / 4096;
                    microphone[i] = x;
                    playback[2 * i] = -x;
                    playback[2 * i + 1] = 0;
                }
                nm_io(0, NULL, (AudioBufferList *)&data, NULL, NULL, NULL, userData);
            }
            for (int frame = 0; frame < 8; ++frame) {
                assert(nm_read(userData, &output[0][0], 480) == 0);
                for (int i = 0; i < 480; ++i) {
                    float x = (float)(frame * 480 + i) / 4096;
                    assert(output[i][0] == -x / 2 && output[i][1] == x);
                }
            }
        }

        // A stalled Python publisher may shed old frames. Never replay seconds of stale speech.
        for (int i = 0; i < 1000; ++i)
            nm_io(0, NULL, (AudioBufferList *)&data, NULL, NULL, NULL, userData);
        assert(nm_read(userData, &output[0][0], 480) == 0);
        assert(capture->written - capture->read <= 48000 / 8);

        // A muted/disabled reference stream can have null data. It should not take the mic down.
        NMCapture *silentTap = [NMCapture new];
        silentTap->micBuffers = 1;
        silentTap->referenceBuffers = 1;
        silentTap->rate = 48000;
        data.buffers[1].mData = NULL;
        nm_io(0, NULL, (AudioBufferList *)&data, NULL, NULL, NULL, (__bridge void *)silentTap);
        if (nm_read((__bridge void *)silentTap, &output[0][0], 256) != 0) return 12;
        for (int i = 0; i < 256; ++i)
            assert(output[i][0] == 0 && output[i][1] == microphone[i]);

        // A noninterleaved output may expose left and right in separate buffers.
        NMCapture *planar = [NMCapture new];
        planar->micBuffers = 1;
        planar->referenceBuffers = 2;
        planar->rate = 48000;
        float right[256] = {0};
        struct { UInt32 count; AudioBuffer buffers[3]; } separate = {
            3, {{1, sizeof(microphone), microphone}, {1, sizeof(microphone), microphone}, {1, sizeof(right), right}}
        };
        nm_io(0, NULL, (AudioBufferList *)&separate, NULL, NULL, NULL, (__bridge void *)planar);
        if (nm_read((__bridge void *)planar, &output[0][0], 256) != 0) return 13;
        for (int i = 0; i < 256; ++i)
            assert(output[i][0] == microphone[i] / 2 && output[i][1] == microphone[i]);

        // Never misroute speaker audio to clean-mic if a device disconnects.
        data.count = 1;
        nm_io(0, NULL, (AudioBufferList *)&data, NULL, NULL, NULL, userData);
        assert(nm_read(userData, &output[0][0], 480) != 0);

        // The settings test opens a microphone only. It needs no system-audio permission.
        NMCapture *micOnly = [NMCapture new];
        micOnly->micBuffers = 1;
        micOnly->rate = 48000;
        userData = (__bridge void *)micOnly;
        nm_io(0, NULL, (AudioBufferList *)&data, NULL, NULL, NULL, userData);
        assert(nm_read(userData, &output[0][0], 256) == 0);
        for (int i = 0; i < 256; ++i)
            assert(output[i][0] == 0 && output[i][1] == microphone[i]);
    }
    return 0;
}
