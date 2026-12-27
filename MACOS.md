# 在 Mac 上运行 NearMate

## 在线安装

[下载 v0.5.0 Mac 安装器](https://github.com/RoversCode/NearMate/releases/download/v0.5.0/NearMate-0.5.0-macOS-arm64.zip)（291 KB）。需要 Apple Silicon 和 macOS 26.2 或更新系统。解压 ZIP 后打开 NearMate Installer。初次打开会显示最大下载量，5 秒后自动开始。可提前选择“暂不下载”或改用完整包。

默认从 GitHub 获取程序，检查个人或系统“应用程序”目录中已有的输入模型，从魔搭补齐缺少的文件。校验完成后，在访达中将 NearMate 拖入“应用程序”。已有旧版时请退出旧版，并替换原位置的应用，避免留下两个副本。完整包和本地文件的用法见[在线安装说明](installer/online/README.md)。

首次下载约 2.98 GB。安装器和应用只有本地签名，未使用 Developer ID 签名，也未通过 Apple 公证，系统可能阻止打开。请参阅 [Apple 的安全说明](https://support.apple.com/zh-cn/102445)和[下载问题排查](https://roverscode.github.io/NearMate/guide/troubleshooting.html#installer)。

## 第一次打开

在访达中打开刚刚安装的 **NearMate**。如果此前选择了个人“应用程序”目录，位置为 `~/Applications/NearMate.app`。只有本地构建时，也可以直接双击 `dist/macos-arm64/NearMate.app`。应用内置 Python、LiveKit、FFmpeg、原生音频组件和输入模型，运行时无需打开终端或安装 Homebrew。

1. 在桌面角色旁选择 **打开控制台**。如果角色被收起，从菜单栏打开控制台，或按 ⌘⌥P。
2. 按向导配置 DeepSeek 和 Qwen。Qwen 需要 API Key 以及百炼 WorkspaceId 或兼容接口地址。密钥只填写在控制台里。天气和后台工作的服务配置可按需添加。
3. 检查电脑时保留检测建议。支持加速的 Apple Silicon 设备会显示 **Apple Metal 显卡加速**。看到 ONNX 使用 CPU 属于正常情况，MLX 和 llama.cpp 分别使用各自的 Metal 实现。
4. 保留默认模型目录。提前安装过的模型会显示为已下载，选择后直接校验、生成试听并确认。优先追求响应速度可以先听 **MOSS**，也可以比较 **Qwen3-TTS 0.6B**。确认后使用选定的模型，软件不会为了提速换成另一个声音。
5. 允许麦克风后，说“你好火花”或“火花同学”。也可以从角色的聊天气泡输入文字。先试一句“给我讲个短故事”，再试试打断、跟进和切换角色。

对话、视觉理解和后台工作按功能访问已配置的在线服务，可能产生费用。语音输入和本地语音合成可以离线推理。提供给在线模型的文字、截图和材料由当前功能与服务配置决定。

如需后台任务，在 **设置 → AI 与服务 → 后台工作** 中填写 Claude Code 兼容服务的地址、主模型和凭据。电脑与浏览器操作还需在技能库启用对应技能。安装包已带 Claude Code 与 cua-driver。浏览器自动化使用 NearMate 专用的浏览器环境，需要在该环境自行登录网站。

### 使用新版聊天窗口

点桌宠旁的聊天气泡。左边读写消息，右边默认显示角色与语音状态、提醒、任务、模型余额和技能。右上角的侧栏按钮可以手动收起和恢复状态栏。点减号收起整个聊天窗，重新打开时草稿和阅读位置会保留。

- 点开场选项会先填入草稿。按 Return 发送，按 Shift + Return 换行。
- 按 ⌘F 查找本次对话里的文字和任务结果。Return 找上一条，Shift + Return 找下一条，Esc 退出查找。
- 鼠标移到消息上可查看发送时间和复制原文。上翻时可点右下角的向下箭头回到最新消息。

如果状态栏显示「麦克风未连接」，仍可发送文字。点击「检查语音设置」查看输入设备。也可前往 macOS **系统设置 → 隐私与安全 → 麦克风**，检查是否允许 NearMate 使用麦克风。授权后重新打开应用。

### 试试改口、续说和记忆

| 场景 | 可以这样试 | 在哪里核对 |
| --- | --- | --- |
| 执行前改口 | 说“明天六点提醒我开会”，立刻补充“不对，改成明天七点”。 | 在控制台的任务页查看提醒，应该只新增一条七点的提醒。已经执行的操作需要另行修改或取消。 |
| 会议改期 | 说“下午五点开项目会，提前十分钟提醒我”。等创建成功后说“项目会改到下午六点了”。 | 聊天窗或桌宠会询问是否将 16:50 调到 17:50。点「同步调整」或说“确认同步提醒”。点「保留原提醒」会维持 16:50。 |
| 从打断处接着听 | 请角色讲一个故事，听过几句后说“停”，稍后说“接着刚才说”。 | 同一角色、同一会话内可在 10 分钟内续说。语音会从估计被打断的句段接上，可能重复半句。 |
| 保存偏好 | 说“我不吃香菜”，在聊天窗口修改、确认或忽略建议。也可以直接说“记住我不吃香菜”。 | 按 ⌘⌥P，进入 **设置 → 长期记忆**。已保存内容支持编辑和删除，待确认建议不会跨后台重启。 |

按 ⌘⌥P，进入 **设置 → 长期记忆**。

- 打开「在线提炼」后使用已配置的 DeepSeek Flash。提炼和跨会话归纳都使用 Flash。它与实时对话分开调用，按用量计费。普通建议需手动确认，关闭发现或重启后台会清空待确认内容。
- 「改期时询问同步提醒」随在线提炼启用，可独立关闭。后台会把改期话语、必要的上一句以及符合条件的待响铃事项和时间交给 Flash 匹配。只处理当前运行期间的提醒。缺少原时间、无法区分同名事项或新提醒时间已过时，原提醒保留。已经响铃的提醒不能改期。重启应用后提醒和调整建议都会消失。
- 用「近况」跟踪安排，用「重要经历」留住有意义的细节。同一事件只保存一次。过期计划未报告结果时显示“结果未知”。
- 「跨会话归纳」会在空闲时从多次已经确认的经历中提议习惯。「主动关心」另行开启，只对单独允许的开放事项在聊天窗口用文字问一次。
- 关闭「在对话中使用记忆」会暂停回忆、归纳与主动关心。若也不希望新的对话片段用于在线提炼，请关闭「在线提炼」。已经发给模型的内容无法从本机撤回。

记录按角色保存在 `~/Library/Application Support/NearMate/personal-memory/`。启用结构化功能时会将该角色旧的 JSON 记录迁移到本机 SQLite，可在控制台导出已确认内容。导出文件是可读文本，请妥善保存。删除记忆不会清除原对话。详见[管理角色的长期记忆](website/guide/chat-and-voice.html#memory)。

### 在 Apple Silicon 上选择接话模型

在 **设置 → 声音与语音 → 接话模型** 选择 **Smart Turn** 或 **VoxTurn**。等「当前使用」显示目标模型后再开口。当前句沿用开口时的模型，选择会在本机保留。正常对话仍由你配置的在线服务生成。

可以用相同的语速分别说「我想订一张……明天去杭州的票」和「明天去杭州」。前一句停半秒再接着说，观察有没有被抢话。后一句说完后听接话是否自然。页面里的毫秒数只计本地判定，不能当成整段回复的等待时间。

- Smart Turn 随应用提供，默认启用。VoxTurn v1 [仅供非商业使用](https://huggingface.co/AustinXiao/voxturn)，首次选择最多下载约 1.62 GB。底座优先从魔搭获取，分类文件来自 Hugging Face。下载完成后逐个核对 SHA-256。
- 模型存放在 `~/Library/Application Support/NearMate/turn-detection/voxturn-v1/`。首次加载时，如果可用磁盘至少约 2.51 GB，应用会尝试生成约 1.25 GB 的 `metal-fp16-v1.safetensors`。这份文件只含模型权重，避免每次启动都重新合并。推理时仍然需要统一内存。空间不足或无法写入时仍可用原始模型。
- 切回 Smart Turn 会释放 VoxTurn 进程并保留文件。要回收空间，请先切回 Smart Turn 并退出应用。只删除上述派生文件，下一次启用时可在本机重建。删除整个模型目录，下次启用需要重新下载。
- 若 VoxTurn 在约 400 毫秒内没有返回，Smart Turn 会优先用 CPU 接手这次判断。设置页会单列总耗时中等待 VoxTurn 的时间。应用会在后台丢弃迟到的答案，恢复后可继续使用原进程。进程退出或持续无响应时，应用会尝试从本地重载一次。重试失败或文件损坏时，可在设置中手动重试。重启不会自动补下载。
- 若一分钟内连续两次等过 VoxTurn 且连备用判断也没有拿到分数，接下来 30 秒暂用 Smart Turn。保护期结束后从下次开口恢复 VoxTurn。可以选择「提前恢复」或让 Smart Turn「保持使用」。
- 详见[语音资源占用与回环实测](tools/apple_eval/runtime-efficiency.md)和[阈值、回放数据及范围](tools/dialogue_eval/README.md)。

如果设置页的接话判断只用了几十毫秒，回答却等了好几秒，请检查语音合成的首包时间和系统内存压力。可以先试用 MOSS，再按音色和等待时间选择。切换音色需要重新试听并确认。[查看语音回放记录](tools/apple_eval/runtime-efficiency.md)

### 安装或升级原生模型

本版 Apple Silicon 应用使用 [StreamVox 3.1.2+realtime.1](installer/macos/vendor/README.md)，基于 [3.1.2](https://github.com/RoversCode/StreamVox/releases/tag/v3.1.2) 增加独立的实时版入口。安装版已包含语音识别、说话结束检测、唤醒和声纹模型。合成模型按需下载，平时只需要安装实际使用的几款。

### 实时版与原版切换

首次设置时，兼容的 Apple Silicon Mac 预选 **StreamVox 24k 实时版（源自 Breeze TTS 2）**。确认前需要完整试听。已确认的音色和已有角色卡的明确选择保持不变。请遵守[原始模型许可](https://huggingface.co/BreezeBlue/Breeze-TTS-2/blob/3e28c5151381a722f1d8661b4118c298caa77aa4/LICENSE)，两版均仅限研究和非商业使用。

1. 打开 **设置 → 声音与语音 → 实时语音合成**，选择 **实时版** 或 **原版**。也可在 **语音与音色** 的完整模型库操作。
2. 若显示 **下载所选版本**，先下载，期间仍能使用原来的语音。下载会校验版本和文件摘要。
3. 选择 **准备并试听所选版本**。这一步会暂停当前语音并释放旧模型。完整播放试听，再点 **确认并使用这套音色**。若中途放弃，可在 **语音与音色** 重新选择原来的模型并确认。

| 版本 | 独立目录 | Apple 权重大小 | 使用建议 |
| --- | --- | ---: | --- |
| [实时版](https://www.modelscope.cn/models/ChengHee/StreamVox-24k-Realtime-Apple) | `breeze-tts-2-realtime-apple` | 3.99 GiB | 对话优先。主干和深度网络使用 8/6/4 位混合量化，声码器混合 FP16 和 FP32。 |
| [原版](https://www.modelscope.cn/models/ChengHee/StreamVox-24k-Dual-Apple) | `breeze-tts-2-gguf` | 5.86 GiB | 需要原始 BF16 生成权重时使用。长句可能要多等几秒。 |

两版均输出 24 kHz 单声道，保留全部 16 个码本。切换时可以使用同一份角色参考录音，试听缓存、版本指纹和模型文件独立。量化会影响音色、发音与节奏，跨语种朗读时更容易遇到错读。优先用与目标语言一致的参考录音。未检测到相应的 Metal 特性或 SDK 固定版本时，不展示实时版选项。

展开「查看所选版本的合成表现」可查看首响时间、合成实时率与供音缺口。至少完成 3 个回答的开头句段且累计生成 6 秒后，点「刷新合成表现」查看本次会话。刷新不会下载权重或中断语音。GPU 被其他任务持续占满时，即使实时版也可能要等待缓冲。

### 下载与兼容性

在原生 arm64 进程中，SDK 会检测 Metal、统一内存与可用的矩阵指令，并同 NearMate 的版本清单一起选择检查点。下载后先核对文件大小与 SHA-256，再切换到完整目录。重复安装可直接校验本机文件，下载中断后可以继续。MLX 检查点已经离线转换，加载时无需校准或重新量化。

- **MOSS** 沿用 `moss-tts-nano-onnx` 这个兼容标识。原生版本在 Metal 上运行全局、局部模型、16 路音频头以及编解码器。运行状态的 `engine_mode` 为 `mlx`，`actual_backends.mlx` 列出各阶段，此时没有 llama.cpp 或 ONNX 会话也属于正常情况。
- **MOSS 结束保护** 位于角色卡语音设置。默认使用原始结束采样。若同一角色偶尔说到一半停止，或句尾拖了很久，可以在 Mac 原生音色克隆模式开启保护，再用相同文本试听。它会根据几帧连续的结束概率调整停句时机，可能影响长停顿。使用续说或关闭采样时，请选择原始结束采样。新版模型还修正了用户回合的起始标记，旧音色可以继续用。
- **已有安装** 如果模型清单、角色设置、参考录音和已确认的音色匹配，仍可继续使用通用模型。升级权重前先退出正在合成的进程。在「语音与音色」中选择「升级并试听 Mac 版」，按提示试听和确认。保留原始素材和音色缓存。跨后端合成时，语气和发音细节可能发生变化。
- **更换设备或回退** 不满足硬件要求时，SDK 可使用通用权重。已有自定义适配器时请先查阅 [StreamVox 兼容性说明](https://github.com/RoversCode/StreamVox/blob/v3.1.2/docs/macos.md)。如需回退，请保留角色目录并使用匹配的安装版和模型清单，将对应版本的完整模型放回原位置。勿从两种模型中手工拼装文件。

### 如何读实时对话判断

在「语音与音色」查看每个原生检查点的播放表现。热首包从请求开始算到预热后的引擎交付第一块音频。首响计入播放缓冲和保留的前导静音，估算用户能听见声音的时间，不含对话模型和声卡延迟。RTF 为合成用时除以生成音频时长。

持续 RTF 小于 1，且供音缺口超过 80 毫秒的句子占比不超过 5%，即显示「支持实时对话」。预计首响单列中位数。首响快慢不影响这个标签。每个句段按已交付的音频和下一包到达时间计算供音缺口，同一句只计一次。这个判断只影响提示，不会换模型、改语速或减少推理步骤。

首屏使用固定权重在 Apple M5、16 GB 统一内存上的[参考数据](tools/apple_eval/RESULTS.md)。StreamVox 24k 实时版、MOSS、Qwen3-TTS 0.6B 和 1.7B、VoxCPM2 在本次测量中均支持实时对话。Breeze 原版和 S2-Pro 的持续合成比播放慢，需要预留较长缓冲。音色、句子、可用内存和同时运行的程序都会影响实际表现。

原生合成只在每轮回答开头清理安静的前缀。检测到微弱辅音、气声或瞬态时，会保留它们和起音前的保护区。只有后续音频供应得上时才缩短静音。连续句段保留原始停顿。Qwen 的因果声码器默认先交付六个 160 毫秒短包，再切换到 320 毫秒。程序按实际到包时间调整缓冲，已裁掉的静音不会计入待播放时长。

模型库会用当前可用统一内存与未加载模型的运行参考值比较，余量较低时给出提示。旧模型释放后，可用量还会变化。应用不会因为瞬时余量不足就改用低位量化。16 GB M5 同时运行其他高内存程序时，S2-Pro 和 Breeze 原版曾在语音输入后的回合等待三十多秒。可查看[双向通话与内存压力记录](tools/apple_eval/RESULTS.md#nearmate-双向语音回环)。

本机完成至少三轮的开头句段且累计生成至少六秒后，刷新设置页可查看最近 12 个完整开头句段的判断。只在内存中保留时长和模型清单标识。取消、未播出的静音和中断的句段不计入统计。重启进程后恢复参考数据。其他机器上的参考结果仅供选型。

### 使用 S2-Pro 4B 和 Breeze TTS 2

本节限本地研究与个人非商业评测。请先核对所选检查点的许可。Breeze 的许可还将产品部署、对外提供应用或 API 服务等列为需要另行书面授权的用途。使用真人参考音前须取得充分的权利和许可，包括本人的明确同意。

两款模型都已接入首次配置、角色卡和对话。在控制台的 **语音与音色** 页面确认运行方式为 **Apple Metal 显卡加速**，选择 **S2-Pro** 或任一 **StreamVox 24k** 版本，完成试听并确认。若使用自己的角色，在角色卡里修改语音绑定后先保存，再点 **应用此角色语音**。保留原来的模型目录即可，不需要转换或覆盖权重。

- **S2-Pro** 对应 4B 版，Mac 版约 6.78 GiB，输出为 44.1 kHz。旧版音色首次在新后端使用时，会根据已确认的参考录音重建音色并预热前缀。
- **StreamVox 24k** 两版都支持原有语气指令。可在角色卡的「模型专属推理参数（JSON）」填写 `{"instruction":"放慢语速，温和地说话"}`。平时留空即可。可用 `[笑]`、`[叹气]`，避免在不需要表演时频繁使用标记。启用双分支语气引导会增加计算量。
- **可选的普通话引导**　如跨语言朗读有错读，可在角色卡的「角色语音绑定 → 高级语音参数（可选） → 模型专属推理参数（JSON）」中尝试 `{"instruction":"请用标准普通话清楚地朗读。"}`。这会改变语气和节奏。如果已有其他参数，保留它们并只修改 `instruction`。保存后重新应用角色语音并试听。
- 首次加载会校验权重、准备推理图并预热。首包时间短也可能需要缓冲。在 16 GB 的 M5 上，S2-Pro 和 Breeze 原版的持续合成速度都低于播放速度，建议提前合成。实时版在本机对照中持续 RTF 为 0.712。平时可以在语音与音色页面切换模型，合成期间仍可打断。切换模型需要重新加载。
- 两款模型的使用条件见 [StreamVox 模型许可表](https://github.com/RoversCode/StreamVox/blob/v3.1.2/docs/model-licenses.md) 和各自模型目录中的许可文件。Breeze 的语气参数可参考 [StreamVox 官方说明](https://github.com/RoversCode/StreamVox/blob/v3.1.2/docs/models/breeze-tts-2.md)。

**Built with Fish Audio**。S2-Pro 适用 [Fish Audio Research License](https://huggingface.co/fishaudio/s2-pro/blob/1de9996b6be38b745688de084d87a5633f714e4e/LICENSE.md)。

**Derived from Breeze TTS 2 by BreezeBlue and licensed for research and non-commercial use only.** 见 [BreezeBlue 模型许可](https://huggingface.co/BreezeBlue/Breeze-TTS-2/blob/3e28c5151381a722f1d8661b4118c298caa77aa4/LICENSE)。

两套模型均限研究和非商业用途。克隆声音前请取得相应授权。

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
| `backend/data/streamvox/ckpts/` | 源码版按需准备的语音模型，兼容设备最多七项 |
| `~/Library/Caches/NearMate/build/` | 本机构建缓存，依赖安装包由 uv 缓存 |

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

在仓库根目录运行。每次打开新终端后，如果 `pnpm --version` 没有显示 9.12.2，先重新执行上面的 `export PATH`。准备步骤使用 uv 管理的 CPython 3.12.13，安装锁定依赖并校验实时资源。启动后可在控制台只下载所选音色。源码和安装版默认使用同一个本机控制端口，切换前请先退出另一份。开发模式用 Ctrl+C 关闭整组服务。

准备所有模型并生成可独立运行的应用时，先退出开发模式，再执行以下命令。已经完成基础环境准备时可以直接执行第二行。

```sh
pnpm macos:setup --all-voices
pnpm macos:build --all-voices
open dist/macos-arm64/NearMate.app
```

- `macos:build` 可以单独生成应用。加上 `--all-voices` 会先检查已安装的合成模型（兼容设备最多七项），复用验证通过的本机文件。缺少 Mac 权重时直接下载到当前用户的默认目录，不会额外下载一份到源码目录。移动应用到另一台 Mac 时，需在目标机器另外准备这些模型。
- 七套原生合成权重的文件大小合计约 26.63 GiB，实际占用可能因文件复用而降低，实时输入资源约 2.2 GiB。应用本身约 3.9 GiB，包含输入模型。构建和下载期间还需要依赖与临时空间。在支持写时复制的 APFS 卷上优先克隆已校验文件。升级前请备份有改动的文件。安装器会替换旧版的模型权重。
- 构建过程会用本机临时签名并验证完整性，适用于本机使用。如需通过系统默认的开发者身份验证，应另行使用 Developer ID 签名并完成 Apple 公证。再分发时请核对各组件的许可。
- Apple Silicon 使用 [本仓库固定的 StreamVox 原生 wheel](installer/macos/vendor/README.md)，包含 [llama.cpp b8683](https://github.com/ggml-org/llama.cpp/releases/tag/b8683) 的 Metal 库。`uv.lock` 固定安装包和摘要。文本断句的可选 SME 算子在 [installer/macos/turn](installer/macos/turn) 单独构建。

## 本机性能与音质检查

### 语音合成

本版以参考音色、发音和自然度为先，取消旧版在加载时使用的 3 位和 4 位混合再量化。实时版使用预先校准的量化权重。低内存设备也可以选择 MOSS 或 Qwen3-TTS 0.6B。以角色自己的音色试听短句和长句，再确定常用模型。使用不同种子、分句或参考录音时，即使保留原始精度，实际语速和情绪也可能不同。

- **首包** 从提交文本到收到第一块有效 PCM。起音还要考虑播放器缓冲、识别、对话服务和声卡的等待。
- **实时率** 用合成耗时除以生成音频的实际时长。大于 1 时，长句通常需要先缓存足够的音频。开始播放后程序保持原采样率和语速。
- **识别与起播** 见 [904 条录音与轮次检测结果](tools/apple_eval/RESULTS.md) 和 [本地复测命令](tools/apple_eval/README.md)。每轮开头会检查前导静音。复测时可分别查看首包、缓冲放行、预计首响和静音处理后仍然存在的播放缺口。
- **复测依据** 见 [3.1 的语音评测与盲听方法](https://github.com/RoversCode/StreamVox/blob/v3.1.2/docs/apple-evaluation.md)。[3.0 的历史性能记录](https://github.com/RoversCode/NearMate/blob/14b5a2a/MACOS.md)采用原来的模型路径、输入和精度设置，不能代表本版。

### 桌面与重启

下列启动时间和帧率来自前一版桌面测试。3.1.1 集成时另外复查了透明窗口隐藏、恢复绘制与键盘焦点，以及 Live2D 动作切换。

NearMate 会检测默认大肥鱼桌宠的待机刷新率。等待唤醒或等待下一句话且连续空闲 8 秒后，如果实测接近 120 Hz，待机动作改为每秒约 60 次更新。听到人声、移动指针、点击或切换模型时解除限制。隐藏时仍停绘，普通 60 Hz 屏和其他角色保留原来的绘制方式。详见[语音和桌宠同时运行的测试](tools/apple_eval/runtime-efficiency.md#桌宠与语音一起运行)。

在这台 Mac 的 Retina 屏上，以空白测试配置启动安装版，角色画布为 960 × 960 像素。在 5 秒内有 601 个动画帧提交 WebGL 绘制，帧间隔中位数 8.3 毫秒，95 分位 8.4 毫秒。隐藏角色时停掉舞台渲染计时器，重新显示时沿用已载入的模型。该测试仅覆盖首次启动界面，实际帧率会随屏幕刷新率、形象和推理负载变化。

使用独立的空白配置启动安装版，退出后立即再开，两次本地控制接口分别在 2.72 和 2.39 秒后就绪。语音模型随后按配置加载。

### 回声消除

安装版三方回环测试使用随包的 LiveKit 服务、真实音频编解码器与回声处理器，以合成帧代替物理设备。测试把扬声器信号延迟 40 毫秒后加入模拟麦克风，最后再叠加独立的 440 Hz 信号。使用系统回采和助手下行音轨作为参考时，各测三轮，回声衰减中位数分别为 23.7 dB 和 23.5 dB。各次均发布了 505 帧，远端都收到了加入的独立信号。实际效果还与麦克风位置、扬声器音量及房间有关。

### 输入与合成的计算设备

- Qwen3-ASR 在 MLX 上运行预先合并的 FP16 编码器和可复用的声学前端。llama.cpp 在 Metal 上解码。Smart Turn 使用 FP32，接近阈值时通过原始图复查。小型唤醒、VAD、声纹验证和文本断句仍可使用 CPU。具备 SME 的 Mac 能直接使用预先准备的整数断句图。
- 两款 Qwen3-TTS 的主干、15 级预测、声纹、参考音编码和因果解码都在 MLX 上运行。主干和预测器的投影矩阵使用可逆字典保存原始 BF16 位模式。文本投影表和波形解码均使用 FP32。VoxCPM2 使用两个 Metal 语言模型，参考编码、局部网络、完整扩散过程与 48 kHz 音频解码都在 GPU 上完成。
- S2-Pro 通过离线校准选择 8 位与 FP16 投影。Breeze 原版使用 BF16 原始权重，深度模型使用可逆字典。这两款使用 FP32 编解码器。实时版使用独立的量化投影和混合精度解码器。S2-Pro 保留十个码本与 44.1 kHz 输出，Breeze 保留十六个码本、语气指令和 24 kHz 输出。两者的通用 GGUF 仍保留原来的 Q8_0 码值。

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
```

`prepare_voices.py --verify-only --install` 先核验已安装的 Mac 权重，缺失时从已验证的本机文件补齐默认目录，不联网。只检查源码目录时去掉 `--install`。基准程序在 Apple Silicon 上默认使用 Metal。可以用 `--model moss-tts-nano-onnx` 单测一款声音。报告记录冷加载、首段可交付音频、完整合成耗时、进程内存和末轮回转文字。首段时间不包含云端等待、声卡延迟或模型加载。

如需同一角色、同一段文字对比通用 GGUF 和原生版本，可以直接导出音频和分包记录。先把完整的通用包放到独立目录，并将下面的 `UNIVERSAL` 指向该目录。脚本只使用内置样本，不会修改个人音色设置。要换另一个内置角色，可在两条命令中都加上 `--role yae-miko`。

```sh
.venv/bin/python installer/macos/benchmark.py --app "$APP" \
  --model s2-pro-4b-gguf --model breeze-tts-2-gguf \
  --audio-dir dist/voice-test/metal --output dist/voice-test/metal.json
.venv/bin/python installer/macos/benchmark.py --app "$APP" --reference --models "$UNIVERSAL" \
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

下面的集成测试按顺序运行七项合成配置。设备不兼容实时版时从列表移除最后一项。它在独立的临时目录中启动安装包内的后端与 LiveKit，用本机模拟接口产生可复现的文字回答。测试客户端接收语音，再把接收到的音频作为下一轮的麦克风输入，检查完整的识别结果和第二次语音回复。原生模型另提交第三轮文字来验证实时性显示。运行前请退出 NearMate，测试不使用个人账号、真实麦克风或屏幕。

```sh
for model in moss-tts-nano-onnx qwen3-tts-clone-0.6b-gguf qwen3-tts-clone-1.7b-gguf voxcpm2-gguf s2-pro-4b-gguf breeze-tts-2-gguf breeze-tts-2-realtime-apple
do
  NEARMATE_TEST_MAC_SESSION=1 NEARMATE_TEST_MAC_SESSION_MODEL="$model" \
    .venv/bin/python -m pytest -q backend/tests/core/test_macos_session.py || break
done
```

## 常见问题

- **打开后没有声音**　先在控制台试听并完成确认，检查系统输出设备和麦克风权限。耳机或音频接口改变后，先尝试“系统默认”。如系统录音未获准，建议使用耳机减少环境回声。
- **S2-Pro 或 Breeze 原版开口慢**　先确认运行方式选择了 Apple Metal。启动时校验并预热一次，之后每轮复用模型和音色前缀。如果其他程序占用大量 GPU 或内存，系统会临时多缓冲几包再播放。生成速度持续落后时要等到接近整句生成完毕，期间仍然可以打断。
- **无法连接控制服务**　Mac 安装版启动时若发现默认的 `127.0.0.1:8765` 被占用，会为这次运行另选本机端口。请从菜单栏或按 ⌘⌥P 打开当前的控制台，之前的浏览器书签可能已失效。开发模式和显式指定 `COMPANION_CONTROL_HTTP_URL` 时保留指定端口。开发时如设置 HTTP 代理，请把 `127.0.0.1,localhost` 加入 `NO_PROXY`。
- **需要排查模型异常**　建议先运行上述验包和模型校验，然后核对控制台显示的运行设备、当前角色和参考音频。请勿手工修改应用内的模型、Python 文件或动态库，否则签名和资源校验会失效。
- **个别形象不在列表中**　随仓库的 Cubism Core 最高支持 MOC 版本 5。Ren 使用版本 6，仍受这个兼容性限制，原有可选形象保持可用。
