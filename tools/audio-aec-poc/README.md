# NearMate 回声消除与音频采集

Windows 使用 WASAPI 回采，macOS 使用 Core Audio。两者都将扬声器和麦克风的同步音频帧送入 LiveKit APM，消除播放回声后发布单声道 `clean-mic`。助手的 `assistant-audio` 仍由桌面角色窗口播放。

## macOS

需要 macOS 14.2 或更高版本。开发环境需安装 Xcode Command Line Tools。首次读取音频设备时，会用系统 clang 编译原生采集库，并按源文件内容和 CPU 架构缓存到 `~/Library/Caches/NearMate/audio/`。安装包自带编译好的库。

- 在控制台刷新设备仅查询设备清单与现有麦克风授权。点击「开始 3 秒测试」只录制选中的麦克风，返回 48 kHz 单声道 WAV。
- 对话需要麦克风权限。若之前拒绝过，请到「系统设置 → 隐私与安全性 → 麦克风」允许 NearMate，按系统提示重新打开应用。
- 若要消除来自其他应用的回声，可在「系统设置 → 隐私与安全性 → 屏幕与系统音频录制」中允许系统音频录制。系统回采不可用时，桌面语音进程仍可用助手音轨消除播报回声。此时其他应用的播放声可能会被麦克风收进来。
- 会话期间保留助手下行音轨和系统回采。两路各自处理同一帧麦克风输入，默认采用系统回采的结果。即使设备没有变化，回采也可能中途静音或错位。此时只有在麦克风波形与播报匹配、下行音轨消回声效果明显更好时，才切到备用结果。匹配过期或系统回采重新占优时自动切回。延迟校准只调整参考音频，不延后麦克风上行。切换设备时清空之前的延迟和滤波状态。
- macOS 播放进程错过一次输出截止时间后，系统回采可能在每个设备缓冲区的固定位置缺失采样，也可能持续返回零。麦克风仍有数据时，读帧不会报错。采集端会检查连续重复的缺口。对于整段静音，只在本次设备连接曾有有效回采、至少 400 毫秒没有回采且麦克风中仍能匹配到助手回声时尝试恢复。
- 恢复时在后台用原来的设备 UID 新建私有采集通道，试读成功后再切换。原通道在此期间继续工作，房间、上行音轨和备用回声消除器不重启。重建失败会保留原通道，连续故障时重试间隔从 5 秒延长至最多 60 秒。若麦克风权限被拒绝，本次设备连接不再尝试重建。诊断事件 `aec-sidecar-tap-recovery` 包含触发原因和切换结果，不包含声音或转写。
- 手动模式以设备 UID 匹配麦克风和扬声器参考。扬声器参考只影响消回声，播放设备仍由 macOS 控制。默认模式会跟随系统切换设备，打开失败时尝试备用麦克风。
- Core Audio 在应用内临时组合麦克风与所选输出参考，以麦克风时钟对齐两路输入。实时回调只向有界缓存写入数据。采样率不一致时两路共用连续重采样器，默认每帧 10 ms。48 kHz 到 16 kHz 的输出滤波器跨帧保留历史，固定群延迟为 2 ms。

在仓库根目录执行以下测试即可用模拟缓冲、合成波形和只读设备清单验证采集链路。测试不会请求麦克风或系统音频授权。

```sh
.venv/bin/python -m pytest tools/audio-aec-poc/tests backend/tests/core/test_macos_audio_devices.py
```

复测同一通话中途失去回采的情况，可用下面的命令运行安装包内的 LiveKit、编解码器和 AEC。测试用模拟设备提供音频，覆盖回采正常、无回采、中途静音、周期性缺口和重建失败。除了检查回声衰减与独立人声信号，还会检查替换后的回采通道能否持续收到播放数据。默认检查 `dist/macos-arm64/NearMate.app`，可用 `NEARMATE_TEST_MAC_APP` 指定其他本机构建。

```sh
NEARMATE_TEST_MAC_BUNDLE=1 NEARMATE_TEST_MAC_SESSION=1 \
  .venv/bin/python -m pytest -q -s backend/tests/core/test_macos_packaged_runtime.py -k echo
```

手动验收时，以下命令会真实录制麦克风和系统播放音频并写到本机。独立 PoC 没有加入实时房间，需允许系统音频录制才能得到扬声器参考。文件可能包含私密内容。

```sh
.venv/bin/python -m audio_aec_poc.main --duration-seconds 10
```

构建安装包时，将下方的目录替换为随包 Python 的 `audio_aec_poc` 目录，在签名前编译 `libnearmate_audio.dylib`。宿主应用应包含 `NSMicrophoneUsageDescription`、`NSAudioCaptureUsageDescription` 和音频输入 entitlement。参见 [Apple Core Audio Tap 说明](https://developer.apple.com/documentation/CoreAudio/capturing-system-audio-with-core-audio-taps)。

```sh
.venv/bin/python tools/audio-aec-poc/src/audio_aec_poc/macos_audio.py --build /path/to/runtime/audio_aec_poc
```

## Windows

```powershell
.venv\Scripts\python.exe -m audio_aec_poc.main --duration-seconds 10
```

默认会使用 `48000 Hz` 作为 AEC 内部采样率，`mic_clean.wav` 默认保存为 `16000 Hz`，并在正式写入 WAV 前预热 AEC `2` 秒。预热阶段只把麦克风和扬声器参考送进 AEC，不写入 `mic_raw.wav`、`speaker_ref.wav`、`mic_clean.wav`，用于让 AEC 先适应当前设备和房间。

如果要对比冷启动效果，可以关闭预热：

```powershell
.venv\Scripts\python.exe -m audio_aec_poc.main --duration-seconds 10 --warmup-seconds 0
```

如果要复现旧版 16k 行为，可以显式指定：

```powershell
.venv\Scripts\python.exe -m audio_aec_poc.main --duration-seconds 10 --sample-rate 16000 --clean-output-sample-rate 16000 --warmup-seconds 0
```

如果要测试“48k AEC + 16k clean 输出”，可以显式指定：

```powershell
.venv\Scripts\python.exe -m audio_aec_poc.main --duration-seconds 10 --sample-rate 48000 --clean-output-sample-rate 16000
```

如果缺少 `soundcard`、`soxr` 等运行依赖，请在仓库根目录同步统一 Python 环境，不要为本 PoC 创建单独的虚拟环境：

```powershell
pnpm python:install
```

## LiveKit sidecar mode

桌面应用进入 LiveKit 实时房间时，可以启动音频 sidecar 作为独立 participant。协议 `0` 本地会话采集默认麦克风和扬声器 loopback reference，经过 LiveKit APM AEC 后发布名为 `clean-mic` 的本地音频轨；宿主进程退出后，sidecar 会通过 `--parent-pid` 自动停止。

sidecar 只在 WTS 协议 `2` 会话中启用 RDP 连续采集：麦克风由 Windows `MediaCapture` 写入临时 WAV，后台 worker 增量读取，先用单个持久的固定比例 SoXR 流转换到 `clean-mic` 发布采样率，再用单个持久的 `audiotsm==0.1.2` WSOLA 流按 0.85 到 1.15 的范围改变时长但保持音高，最后放入固定容量 ring buffer。时钟控制器用滑动窗口估算 RDP 样本实际到达速率，并以约 2 秒缓冲目标做小幅闭环调速；到达时刻不会改变样本顺序，也不会改变 SoXR 比例。RDP 不打开扬声器 loopback，也不使用 AEC，`clean-mic` 直接发布时钟恢复后的原始麦克风。设备通过 soundcard endpoint GUID 映射到 WinRT 音频采集设备，启动前积累约 2 秒音频以吸收 RDP 交付抖动，最大积压约 5 秒。协议 `0`、协议 `1`、未知协议和 WTS 查询失败都保留原有低延迟 AEC。RDP 需要安装项目锁定的 Windows Runtime Python 依赖，不能用 DirectShow 或 PortAudio 作为 fallback。

```powershell
.venv\Scripts\python.exe -m audio_aec_sidecar.main `
  --livekit-url "wss://livekit.example" `
  --token "<desktop-aec-token>" `
  --room-name "desktop-room" `
  --identity "desktop-aec-worker" `
  --parent-pid $PID `
  --sample-rate 48000 `
  --clean-output-sample-rate 16000 `
  --warmup-seconds 2 `
  --debug-output-dir "tools/audio-aec-poc/output/sidecar-debug"
```

`--debug-output-dir` 是可选参数。启用后会在指定目录下为每次运行创建一个 UTC 时间戳子目录，并在其中写出 `mic_raw.wav`、`speaker_ref.wav`、`mic_clean.wav` 和 `diagnostics.json`。本地模式下三路 WAV 分别对应 AEC 前麦克风、扬声器参考和实际发布前的 clean 麦克风；RDP 模式下三路都使用发布采样率，`speaker_ref.wav` 是零参考，`mic_raw.wav` 与 `mic_clean.wav` 都是未经过 AEC、但已经经过固定 SoXR 与 WSOLA 时钟恢复的原始麦克风。`diagnostics.json` 记录本轮开始/结束时间、发布帧数、输入速率、ring buffer 水位、WSOLA 速度和失败原因。调试文件可能包含本地语音内容，只应写入本机开发目录，不要提交到版本库。

## 输出

每次运行会生成：

```text
tools/audio-aec-poc/output/<run-id>/
  mic_raw.wav
  speaker_ref.wav
  mic_clean.wav
  diagnostics.json
  manifest.json
```

- `mic_raw.wav`：原始麦克风输入。
- `speaker_ref.wav`：系统扬声器 loopback reference。
- `mic_clean.wav`：LiveKit APM AEC 处理后的麦克风输入，可通过 `--clean-output-sample-rate` 单独指定保存采样率。
- `manifest.json`：设备名、AEC 内部采样率、clean 输出采样率、正式运行时长、预热时长和处理统计。

## 本地 AEC 验收

1. 启动工具。
2. 电脑扬声器播放拼音或伴侣 TTS。
3. 人不说话。
4. 停止录制。
5. 听三份 WAV。

通过标准：

```text
mic_raw.wav 能听到扬声器声音。
speaker_ref.wav 能听到扬声器声音。
mic_clean.wav 里的扬声器声音明显变小。
```

## RDP 连续采集验收

1. 通过 Mac Windows App 建立 RDP 连接，并确认 RDP 麦克风重定向已开启。
2. 启动桌面应用或 sidecar。
3. 说连续句子，不需要播放助手语音。
4. 停止运行，听 `mic_raw.wav` 和 `mic_clean.wav`。

通过标准：

```text
用户声音连续，没有周期性一秒有声、半秒静音。
mic_clean.wav 与 mic_raw.wav 的有效语音长度基本一致。
LiveKit 后端出现 VAD/ASR 记录。
```
