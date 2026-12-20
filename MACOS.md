# 在 Mac 上运行 NearMate

## 第一次打开

如果已安装，双击访达中个人“应用程序”文件夹里的 **NearMate**（`~/Applications/NearMate.app`）。只有本地构建时，也可以直接双击 `dist/macos-arm64/NearMate.app`。应用内置 Python、LiveKit、FFmpeg、原生音频组件和输入模型，运行时无需打开终端或安装 Homebrew。

1. 在桌面角色旁选择 **打开控制台**。如果角色被收起，从菜单栏打开控制台，或按 ⌘⌥P。
2. 按向导配置 DeepSeek 和 Qwen。Qwen 需要 API Key 以及百炼 WorkspaceId 或兼容接口地址。密钥只填写在控制台里。天气和后台工作的服务配置可按需添加。
3. 检查电脑时保留检测建议。支持加速的 Apple Silicon 设备会显示 **Apple Metal 显卡加速**。看到 ONNX 使用 CPU 属于正常情况，MLX 和 llama.cpp 分别使用各自的 Metal 实现。
4. 保留默认模型目录。提前安装过的模型会显示为已下载，选择后直接校验、生成试听并确认。优先追求响应速度可以先听 **MOSS**，也可以比较 **Qwen3-TTS 0.6B**。确认后使用选定的模型，软件不会为了提速换成另一个声音。
5. 允许麦克风后，说“你好火花”或“火花同学”。也可以从角色的聊天气泡输入文字。先试一句“给我讲个短故事”，再试试打断、跟进和切换角色。

对话、视觉理解和后台工作按功能访问已配置的在线服务，可能产生费用。语音输入和本地语音合成可以离线推理。提供给在线模型的文字、截图和材料由当前功能与服务配置决定。

如需后台任务，在 **设置 → AI 与服务 → 后台工作** 中填写 Claude Code 兼容服务的地址、主模型和凭据。电脑与浏览器操作还需在技能库启用对应技能。安装包已带 Claude Code 与 cua-driver。浏览器自动化使用 NearMate 专用的浏览器环境，需要在该环境自行登录网站。

### 使用 S2-Pro 4B 和 Breeze TTS 2

两款模型都已接入首次配置、角色卡和对话。在控制台的 **语音与音色** 页面确认运行方式为 **Apple Metal 显卡加速**，选择 **S2-Pro** 或 **Breeze TTS 2**，完成试听并确认。若使用自己的角色，在角色卡里修改语音绑定后先保存，再点 **应用此角色语音**。保留原来的模型目录即可，不需要转换或覆盖权重。

- **S2-Pro** 对应 4B 版，原文件约 7.96 GiB，输出为 44.1 kHz。旧版音色首次在新后端使用时，会根据现有参考码在内存中重建前缀。
- **Breeze TTS 2** 约 6.89 GiB，输出为 24 kHz。可在角色卡的「模型专属推理参数（JSON）」填写 `{"instruction":"放慢语速，温和地说话"}`。平时留空即可。可用 `[笑]`、`[叹气]`，避免在不需要表演时频繁使用标记。启用双分支语气引导会增加计算量。
- 首次加载会校验权重、准备推理图并预热。量化只在内存中进行，原始 GGUF 保持只读。平时可以在语音与音色页面切换模型，合成期间仍可打断。切换模型需要重新加载。
- 两款模型的使用条件见 [StreamVox 模型许可表](https://github.com/RoversCode/StreamVox/blob/v2.1.2/docs/model-licenses.md) 和各自模型目录中的许可文件。Breeze 的语气参数可参考 [StreamVox 官方说明](https://github.com/RoversCode/StreamVox/blob/v2.1.2/docs/models/breeze-tts-2.md)。

### 权限与快捷键

在 **系统设置 → 隐私与安全性** 中按使用需求授权。首次授权或更换本地签名后，如果系统提示重新打开应用，请先从菜单栏彻底退出 NearMate。

| 功能 | 默认操作 | 所需权限 |
| --- | --- | --- |
| 进入或退出跟进模式，停止当前语音 | ⌃⌥空格 | 语音输入需要麦克风 |
| 显示或收起角色 | ⌘⌥P | 无额外权限 |
| 把选中的文字、图片或文件作为材料 | ⌘⌥C | 辅助功能，用于复制选区并恢复剪贴板 |
| 屏幕理解 | 提交需要画面上下文的对话 | 屏幕与系统音频录制 |
| 回声消除 | 语音对话时自动运行 | 允许系统音频录制可使用扬声器回采。没有回采时使用助手的下行音轨作参考 |
| 电脑操作 | 配置后台工作并按需授权 | 具体操作可能需要辅助功能、屏幕录制或自动化权限 |

⌘ 是 Command，⌥ 是 Option，⌃ 是 Control。全局快捷键可在控制台更改。音频设备默认跟随系统，也可在控制台指定麦克风和扬声器参考设备。实际播放设备由 macOS 选择。

### 数据和模型

| 位置 | 内容 |
| --- | --- |
| `~/Library/Application Support/NearMate/` | 安装版配置、角色卡、语音绑定和日志。包含私人数据，请勿整个文件夹对外发送 |
| `~/Library/Application Support/NearMate/streamvox/ckpts/` | 安装版的默认语音模型目录 |
| `backend/ckpt/` | 源码版的唤醒、声纹、VAD、轮次检测和 Qwen3-ASR 模型 |
| `backend/data/streamvox/ckpts/` | 源码版准备的六套语音合成模型 |
| `~/Library/Caches/NearMate/build/` | 构建时下载并校验的 StreamVox 和 llama.cpp 归档 |

安装包使用仓库中的原始种子角色，不复制开发环境的账号、聊天内容、音色缓存或个人角色设置。更新时保留用户目录。跨机器迁移建议用控制台导入角色、重新绑定本机模型并试听。Windows 盘符和设备编号无法直接在 Mac 上使用。

## 开发与打包

在 Apple Silicon 原生终端中运行。源码入口要求 macOS 15 或更新版本，具体可用版本取决于本机安装的原生组件。已验证的设备是 Apple M5、16 GB 统一内存、macOS 26.4。本机打出的应用最低为 macOS 26.2，打包脚本根据实际库的部署目标写入 Info.plist。其他系统版本建议在目标系统重新构建。Intel Mac 没有经过实机验证。

准备 Xcode Command Line Tools、Git、Node.js 22、项目指定的 pnpm 9.12.2、uv、FFmpeg 和 LiveKit Server。可用 `xcode-select -p` 确认编译工具，缺少时执行 `xcode-select --install`。以下 Corepack 命令在仓库内启用指定版本的 pnpm，不会更改其他项目的全局版本。

```sh
brew install uv ffmpeg livekit
mkdir -p .tools/bin
corepack enable --install-directory "$PWD/.tools/bin" pnpm
export PATH="$PWD/.tools/bin:$PATH"
pnpm --version
pnpm macos:setup
pnpm dev
```

在仓库根目录运行。每次打开新终端后，如果 `pnpm --version` 没有显示 9.12.2，先重新执行上面的 `export PATH`。准备步骤使用 uv 管理的 CPython 3.12.13，安装锁定依赖并校验实时资源。启动后可在控制台只下载所选音色。源码和安装版共享本机控制端口，切换前请先退出另一份。开发模式用 Ctrl+C 关闭整组服务。

准备所有模型并生成可独立运行的应用时，先退出开发模式，再执行以下命令。已经完成基础环境准备时可以直接执行第二行。

```sh
pnpm macos:setup --all-voices
pnpm macos:build --all-voices
open dist/macos-arm64/NearMate.app
```

- `macos:build` 可以单独生成应用。加上 `--all-voices` 会校验并按需下载六套合成模型，将它们安装到当前用户的默认模型目录。移动应用到另一台 Mac 时，需在目标机器另外准备这些模型。
- 六套合成权重合计约 23.31 GiB，实时输入资源约 2.2 GiB。应用本身约 3.9 GiB，包含输入模型。构建和下载期间还需要依赖与临时空间。在支持写时复制的 APFS 卷上优先克隆已校验文件。已有同名目录校验不通过时会保留原文件并提示检查。
- 构建过程会用本机临时签名并验证完整性，适用于本机使用。公开发行需另行处理 Developer ID 签名、公证和相关组件再分发条件。
- macOS 使用固定的 [StreamVox 源码](https://github.com/RoversCode/StreamVox/tree/7b8080ced6411af61384293156c4a3a274fbe0f0)、[llama.cpp b8683](https://github.com/ggml-org/llama.cpp/releases/tag/b8683) 和[本地补丁](installer/macos/streamvox/macos.patch)。构建脚本核验原始归档 SHA-256，Windows 继续使用锁定的官方 wheel。完整模型清单见[实时输入](installer/realtime-assets.json)与[语音合成](installer/model-catalog.json)。

## 本机性能与音质检查

在 Apple M5、16 GB 统一内存、macOS 26.4 上测试本机签名应用。使用火花的参考录音，固定种子 42。每款模型先合成一次，再测三次取中位数。长句为「先检查一下麦克风，然后打开日历。你还可以随时叫我停下来。」

| 模型 | 加载、校验和预热 | 首次准备音色 | 首包 | 预计起音 | 生成 1 秒语音用时 | 推理进程峰值 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| S2-Pro 4B | 5.76 秒 | 1.21 秒 | 226 毫秒 | 246 毫秒 | 0.819 秒 | 4.19 GiB |
| Breeze TTS 2 | 3.92 秒 | 0.56 秒 | 127 毫秒 | 147 毫秒 | 0.651 秒 | 4.77 GiB |
| MOSS-TTS-Nano | 0.97 秒 | 0.47 秒 | 55 毫秒 | 55 毫秒 | 0.206 秒 | 2.04 GiB |
| Qwen3-TTS 0.6B | 1.22 秒 | 0.93 秒 | 239 毫秒 | 299 毫秒 | 0.347 秒 | 2.67 GiB |
| Qwen3-TTS 1.7B | 1.74 秒 | 0.94 秒 | 340 毫秒 | 684 毫秒 | 0.462 秒 | 2.75 GiB |
| VoxCPM2 | 3.41 秒 | 1.59 秒 | 240 毫秒 | 526 毫秒 | 0.580 秒 | 3.62 GiB |

- **首包** 从提交完整合成文本到交付第一段 PCM，已计入防断音缓冲。预计起音还考虑静音检测和保留的前导静音。两者都不含模型加载、首次创建角色音色、云端等待和声卡延迟。同一模型可以跨轮复用。生成用时为合成时间除以音频时长，数值越低越快。
- **首次开口** 加载模型、准备音色后提交第一句，S2 和 Breeze 的首包分别用了 617 毫秒和 133 毫秒。上表的首包与预计起音列使用后续三次合成的结果。
- **同一句话** 旧版 S2 首包为 8.77 秒，每秒语音需要 1.748 秒计算。用新版的原始 GGUF 路径复测，S2 首包为 9.32 秒，Breeze 为 7.02 秒。原始路径在速度不足时会先等整句生成完成。每轮都重新合成，未预存答句、变速或切换小模型。
- **日常短句** 改读「我想听你讲一个关于海边的故事。」时，S2 首包为 234 毫秒，每秒语音生成用时 0.881 秒。Breeze 首包为 138 毫秒，每秒语音生成用时 0.750 秒。两款共测 8 次，Breeze 其中一轮出现了 11.7 毫秒的句内供音缺口。
- **连续性** 使用火花测六款模型的长句，24 次合成均未观察到句内供音缺口。用八重神子复测 S2 和 Breeze 的长句，8 次合成均未观察到句内供音缺口。缺口根据每个音频块到达的时刻和已交付时长估算，包含冷态首轮。两款的生成速度在本次测试中均快于播放。GPU 争用和系统内存压力会使等待增长，极端情况下仍可能停顿。该指标不包含声卡和网络。
- **连续多句** 在同一轮回答内连续生成三至四句，共测三轮。S2 三次均连续供音，Breeze 三次均连续供音。前句仍在播放时，下一段可以直接接上。取消和切换角色后重新判断缓冲。「连续多句」按各包实际到达时刻模拟播放，供音不足的部分保留等长静音。
- **内存** 每 50 毫秒采集一次系统的物理占用 `ri_phys_footprint`，包括输入模型、当前合成和解码进程。未计桌面界面和部分可回收文件映射。旧版 S2 峰值约 3.45 GiB，MLX 需要将打包后的权重常驻统一内存，速度提升伴随着这项开销。在 12 组交替运行的单步测试中，扩大部分前馈层的量化分组使 S2 两个网络的 MLX 活跃分配合计减少约 36 MiB。该差值仅比较优化版的两种分组。不同模型的测量值不可相加。
- **语音输入** 使用 6.008 秒的参考录音，Qwen3-ASR 推荐加速与 CPU 的中位用时分别为 358 毫秒和 1.16 秒。Silero VAD、唤醒词、CAM++ 声纹分别用时 12.9、58.5、43.0 毫秒。Smart Turn 单窗口 5.0 毫秒。中文和多语言文本断句单条分别用时 15.9 和 16.1 毫秒。
- **纯 CPU** 使用相同火花长句，S2 和 Breeze 首包分别需要 17.27 秒、9.45 秒。在这台电脑上，这两款语音建议打开 Apple Metal。

### 会话延迟

使用安装包的 LiveKit、断句、语音识别和合成，聊天接口在本机返回固定文字。第一轮输入文字，第二轮将听到的语音作为上行输入。每款各测一轮，未使用真实云端、物理麦克风或扬声器。

| 模型 | 提交文字到收到第一帧有效语音 | 末帧输入语音提交到收到第一帧回复 |
| --- | ---: | ---: |
| S2-Pro 4B | 478 毫秒 | 1.84 秒 |
| Breeze TTS 2 | 250 毫秒 | 1.91 秒 |

### 如何比较音质

本机交付目录 `dist/macos-arm64/试听/index.html` 可以离线打开。选择火花或八重神子，切换 8 句不同的文本，点击「随机盲听」后再揭晓。录音保留模型本来的音量、停顿和语速。第 1 句附首包、内存与速度，另有「连续多句」和六款模型的加速与 CPU 对照。此网页由本次测量数据生成，重新构建应用时不会自动生成。

每种模型用两位角色分别朗读 8 句中文。以下按原始路径 → 加速路径记录结果。Qwen3-ASR 回转文本忽略标点和空格，声纹为 CAM++ 与各自参考录音的余弦相似度，按火花、八重神子的顺序列出。

- S2-Pro 4B 逐字匹配 13/16 → 16/16，声纹相似度均值依次为 0.5489 → 0.5551、0.8065 → 0.8095。
- Breeze TTS 2 逐字匹配 15/16 → 16/16，声纹相似度均值依次为 0.6908 → 0.6786、0.8181 → 0.8104。

这组扩展样本单独在源码版中执行，计时不含输入模型。加速后的 S2 有一次 35 毫秒的供音缺口，Breeze 未观察到缺口。原始的分包和会话数据保存在交付目录的 `benchmark*.json`、`voice-quality.json` 和 `session-timings.json` 中。为了方便核对，`benchmark-before.json` 保留旧版数据，`benchmark-reference.json` 和 `benchmark-alt-reference.json` 记录新版原始 GGUF 路径的两位角色对照。后者的 Breeze 有一轮出现约 1.75 秒的供音缺口。

文字和声纹指标只能辅助排查漏字与音色偏移。自回归抽样会放大细微数值变化，导致重音、气息、停顿和音长不同。实际使用前请试听自己的角色。

### 桌面与重启

在这台 Mac 的 Retina 屏上，以空白测试配置启动安装版，角色画布为 960 × 960 像素。在 5 秒内有 601 个动画帧提交 WebGL 绘制，帧间隔中位数 8.3 毫秒，95 分位 8.4 毫秒。隐藏角色时停掉舞台渲染计时器，重新显示时沿用已载入的模型。该测试仅覆盖首次启动界面，实际帧率会随屏幕刷新率、形象和推理负载变化。

使用独立的空白配置启动安装版，退出后立即再开，两次本地控制接口分别在 2.72 和 2.39 秒后就绪。语音模型随后按配置加载。

### 回声消除

安装版三方回环测试使用随包的 LiveKit 服务、真实音频编解码器与回声处理器，以合成帧代替物理设备。测试把扬声器信号延迟 40 毫秒后加入模拟麦克风，最后再叠加独立的 440 Hz 信号。使用系统回采和助手下行音轨作为参考时，各测三轮，回声衰减中位数分别为 23.7 dB 和 23.5 dB。各次均发布了 505 帧，远端都收到了加入的独立信号。实际效果还与麦克风位置、扬声器音量及房间有关。

### 保持原模型的优化

- **输入与断句**　Qwen3-ASR 在 MLX 上运行现有 FP16 编码器，llama.cpp 使用 Metal 解码。Smart Turn 保留 FP32，概率接近决策阈值时用原始 ONNX 复算。具备 SME 矩阵指令的机器可在 CPU 上加速两款文本断句模型的大型整数乘法。实测单条约从 66 毫秒缩短到 16 毫秒，校验样本的概率和隐藏层输出与原始实现一致。其他机器继续使用原始 ONNX 图。
- **语音合成**　MOSS 共用两阶段的 FP32 权重，只缓存固定的角色参考及模板。两款 Qwen3-TTS 分块提交声码，保留尾部预读帧。VoxCPM2 只在能逐位恢复原始权重时压缩矩阵存储。多个 GGUF 模型根据输入扩展上下文缓存，保持原有上限。
- **S2-Pro** 直接从已验证的 Q8_0 权重逐层读取。用与用户无关的固定模拟输入估计各层通道强度，在内存中进行 3 位和 4 位混合量化。注意力每 64 个权重一组，语义主干的下投影和快速网络的前馈投影按 128 个权重分组。保留十个码本，语义候选保留全部 4096 个合法标记及结束符。第一包 5 帧，接下来两包各 3 帧，再按 4 帧连续解码。
- **Breeze TTS 2** 主干保留 Q8_0，深度解码投影为 4 位。文本编码使用半精度注意力、8 位前馈投影和单精度归一化。每帧生成完整的 16 个码本，保留全部解码历史。默认 2 帧一包。
- **结果核对**　开发时将两位内置角色的 26 段音频及 14 段合成音频分别交给 CPU 与 MLX/Metal 识别，40 段转写全部一致。另有合成波形、码本、特征和断句输出的自动对照测试。浮点运算及采样可能使不同后端产生不同波形，转写一致也不能代替主观音质判断。切换声音前请用控制台试听。

## 在本机复测

以下命令均在仓库根目录执行。完整模型测试需要 `--all-voices`，默认双向测试使用安装版的 MOSS。测试以隔离的临时配置运行，聊天服务在本机模拟，麦克风由第一轮真实合成的声音代替。测试不会验证真实云端密钥、物理麦克风、扬声器或系统隐私授权。

```sh
APP="dist/macos-arm64/NearMate.app"
.venv/bin/python installer/macos/verify.py "$APP"
.venv/bin/python installer/macos/prepare_voices.py --verify-only --install
NEARMATE_TEST_MAC_WINDOW=1 pnpm check
pnpm desktop:test:live2d-integration
NEARMATE_TEST_MAC_BUNDLE=1 NEARMATE_TEST_MAC_MODELS=1 NEARMATE_TEST_MAC_SESSION=1 \
  .venv/bin/python -m pytest -q backend/tests tools/audio-aec-poc/tests
.venv/bin/python installer/macos/benchmark.py --app "$APP" --rounds 3 \
  --output dist/macos-arm64/benchmark.json
.venv/bin/python installer/macos/benchmark.py --app "$APP" --backend cpu --rounds 3 \
  --output dist/macos-arm64/benchmark-cpu.json
```

`prepare_voices.py --verify-only --install` 从已验证的本机文件补齐默认模型目录，不联网。只检查源码目录时去掉 `--install`。基准程序可用 `--backend cpu` 单测 CPU，或用 `--model moss-tts-nano-onnx` 单测一款声音。报告记录冷加载、首段可交付音频、完整合成耗时、进程内存和末轮回转文字。首段时间不包含云端等待、声卡延迟或模型加载。

如需同一角色、同一段文字对比原始 GGUF 和加速版本，可以直接导出音频和分包记录。脚本只使用内置样本，不会修改个人音色设置。要换另一个内置角色，可在两条命令中都加上 `--role yae-miko`。

```sh
.venv/bin/python installer/macos/benchmark.py --app "$APP" \
  --model s2-pro-4b-gguf --model breeze-tts-2-gguf \
  --audio-dir dist/voice-test/metal --output dist/voice-test/metal.json
.venv/bin/python installer/macos/benchmark.py --app "$APP" --reference \
  --model s2-pro-4b-gguf --model breeze-tts-2-gguf \
  --audio-dir dist/voice-test/reference --output dist/voice-test/reference.json
```

`--reference` 只在这次测试中设置 `NEARMATE_MAC_TTS_REFERENCE=1`，使用两款模型的原始 GGUF 生成路径。也可以用 `--text "我想听你讲一个关于海边的故事。"` 更换朗读内容。报告中 `chunk_traces` 给出每个音频块到达的时间及可播放时长，`estimated_first_sound_ms` 加上静音门控和保留的前导静音。默认加速时这两款模型的结果中应有 `apple_streaming: true`。

在这台 Mac 上复测 Breeze 原始路径时，llama.cpp 记录了可选的 [Metal Tensor API 探测](https://github.com/ggml-org/llama.cpp/blob/b8683/ggml/src/ggml-metal/ggml-metal-device.m#L599-L618)编译错误和关闭该特性的提示，随后完成生成。默认的 MLX 合成路径没有出现这个错误。如果初始化中断或没有输出音频，应检查实际后端和错误日志。

如需单独检查安装版回声消除并查看两条参考路径的测量值，可运行下列命令。

```sh
NEARMATE_TEST_MAC_BUNDLE=1 NEARMATE_TEST_MAC_SESSION=1 \
  .venv/bin/python -m pytest -q -s backend/tests/core/test_macos_packaged_runtime.py -k echo
```

下面的集成测试按顺序运行六种声音。它在独立的临时目录中启动安装包内的后端与 LiveKit，用本机模拟接口产生可复现的文字回答。测试客户端接收语音，再把接收到的音频作为下一轮的麦克风输入，检查完整的识别结果和第二次语音回复。运行前请退出 NearMate，测试不使用个人账号、真实麦克风或屏幕。

```sh
for model in moss-tts-nano-onnx qwen3-tts-clone-0.6b-gguf qwen3-tts-clone-1.7b-gguf voxcpm2-gguf s2-pro-4b-gguf breeze-tts-2-gguf
do
  NEARMATE_TEST_MAC_SESSION=1 NEARMATE_TEST_MAC_SESSION_MODEL="$model" \
    .venv/bin/python -m pytest -q backend/tests/core/test_macos_session.py || break
done
```

## 常见问题

- **打开后没有声音**　先在控制台试听并完成确认，检查系统输出设备和麦克风权限。耳机或音频接口改变后，先尝试“系统默认”。如系统录音未获准，建议使用耳机减少环境回声。
- **S2-Pro 或 Breeze 开口慢**　先确认运行方式选择了 Apple Metal。启动时校验并预热一次，之后每轮复用模型和音色前缀。如果其他程序占用大量 GPU 或内存，系统会临时多缓冲几包再播放。纯 CPU 和原始 GGUF 路径遇到持续慢速时可能等整句生成完毕，可随时打断。
- **无法连接控制服务**　确认没有同时运行开发版和安装版，检查本机 `127.0.0.1:8765` 的端口冲突。开发时如设置 HTTP 代理，请把 `127.0.0.1,localhost` 加入 `NO_PROXY`。
- **需要排查模型异常**　建议先运行上述验包和模型校验，再尝试控制台提供的 CPU 运行方式。请勿手工修改应用内的模型、Python 文件或动态库，否则签名和资源校验会失效。
- **个别形象不在列表中**　随仓库的 Cubism Core 最高支持 MOC 版本 5。Ren 使用版本 6，仍受这个兼容性限制，原有可选形象保持可用。
