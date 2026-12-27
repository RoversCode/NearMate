<p align="center">
  <a href="https://roverscode.github.io/NearMate/"><img src="./website/assets/images/near-voice.svg" width="100%" alt="NearMate · 说错能改，打断能续。改口示例：把明早六点的会议提醒改到七点。"></a>
</p>

<p align="center">
  <strong>NearMate 是住在桌面上的开源语音助手。</strong><br>
  喊声「你好火花」，问她屏幕上的报错是什么意思，或把文件交给她处理。她干活时，你还能接着聊。
</p>

<p align="center">
  <a href="https://github.com/RoversCode/NearMate/releases/download/v0.5.0/NearMate-0.5.0-Windows-x64.exe"><img src="./website/assets/images/download-windows.svg" width="164" alt="下载 Windows x64 安装器，EXE，238 KB"></a>
  <a href="https://github.com/RoversCode/NearMate/releases/download/v0.5.0/NearMate-0.5.0-macOS-arm64.zip"><img src="./website/assets/images/download-mac.svg" width="164" alt="下载 Apple Silicon Mac 安装器，ZIP，291 KB"></a>
</p>

<p align="center">
  <a href="https://github.com/RoversCode/NearMate/releases/tag/v0.5.0"><strong>v0.5.0</strong></a> ·
  <a href="https://roverscode.github.io/NearMate/#film">▶ 实机演示</a> ·
  <a href="https://roverscode.github.io/NearMate/guide/">使用手册</a> ·
  <a href="#从源码开发">开发</a> ·
  <a href="https://roverscode.github.io/NearMate/#community">交流群</a>
</p>

## 「火花，把录音转成 MP3。」

把录音拖进聊天窗口，说完就能继续做手头的事。中途问一句「做到哪一步了？」就能了解进度。图中这段 **80 分钟的录音从 141.5 MB 变成 36.7 MB**，时长不变。点结果卡上的文件夹就能找到成品。

[![NearMate 实机画面，左侧是音频转换结果与可打开的 MP3 文件，右侧是自选桌面形象。点击观看演示。](./website/assets/images/desktop-demo.jpg)](https://roverscode.github.io/NearMate/#film)

[看 2 分 37 秒实机演示](https://roverscode.github.io/NearMate/#film) · [下载 1080p 视频](https://github.com/RoversCode/NearMate/releases/download/v0.2.0/NearMate-Product-Film-1080p.mp4) · [配置文件处理所需的后台工作](https://roverscode.github.io/NearMate/guide/optional-services.html#background-work)

## 试着打断她

| 你可以这样说 | 接下来会怎样 |
| --- | --- |
| 「明早六点提醒我开会……不对，改成七点。」 | 动手前改口，只设七点这一条。还在等执行时说「算了」，这条就不设了。 |
| 「给我讲个故事。」说到一半叫「停」，回来再说「接着刚才说」。 | 同一角色、同一会话里，10 分钟内能从刚才的句子续听。说「嗯嗯」时，她会接着讲。 |
| 「我不吃香菜。」 | 如果弹出记忆建议，可以修改、确认或忽略。确认后才会保存。也可以明确说「记住我不吃香菜」。 |

语音转写结束后，创建提醒、打开应用或启动后台工作前至少留出 0.8 秒。续听时可能重复半句。**叫停播报只会让她停下说话**，要停下正在做的事，请说「取消刚才那个任务」。已经完成的外部操作不会自动撤销。

<details>
<summary>她怎么分辨「停一下」和「听一下」？</summary>

语音输入会结合首字声调、当前是否在播报，以及刚才有没有聊到音频或问你要不要听来判断。比如刚聊过录音，或你说「听一下这段录音」，会保留听取请求。文字输入保持原样。

短词仍可能受口音、噪声或声纹验证影响。试试「请先停一下」。续听不会重复执行工具或重播授权请求。[了解插话和续说](https://roverscode.github.io/NearMate/guide/chat-and-voice.html#interruptions)

</details>

## 下载与安装

**先选一个小安装器。** 打开后会显示预计下载量，5 秒后自动开始，支持暂停和断点续传。下表的流量不含首次设置时另选的语音合成模型。

| 系统 | 在线安装器 | 首次下载约需 |
| --- | --- | --- |
| Windows 10 / 11 x64 | [下载 EXE · 238 KB](https://github.com/RoversCode/NearMate/releases/download/v0.5.0/NearMate-0.5.0-Windows-x64.exe) | 默认通用版 2.95 GB，兼容 NVIDIA 显卡可选 CUDA 版 4.10 GB |
| Apple Silicon · macOS 26.2+ | [下载 ZIP · 291 KB](https://github.com/RoversCode/NearMate/releases/download/v0.5.0/NearMate-0.5.0-macOS-arm64.zip) | 2.98 GB，解压后打开 NearMate Installer |

程序由 GitHub 提供，输入模型从魔搭补齐，已有的同版模型会先校验再复用。魔搭不通可切换 GitHub 完整包。网络受限时可在其他设备[下载整组分卷](https://roverscode.github.io/NearMate/#download)，再选「本地文件」。升级前请先退出旧版，Mac 请替换原位置的应用。

> **签名提示**　Windows 安装器暂无发行者签名。Mac 版仅使用本地签名，未经 Developer ID 签名与 Apple 公证。系统可能提示或阻止运行。[SHA-256 校验文件](https://github.com/RoversCode/NearMate/releases/download/v0.5.0/SHA256SUMS.txt)用于检查文件完整性，不能证明发行者身份。[安装问题排查](https://roverscode.github.io/NearMate/guide/troubleshooting.html#installer)

在 Apple Silicon 上，可到 **设置 → 声音与语音 → 接话模型** 选择 [VoxTurn](MACOS.md#在-apple-silicon-上选择接话模型)。它在本机判断说话是否结束，约需另下载 1.62 GB，仅供非商业使用。响应较慢时由内置 Smart Turn 接手当句，之后会尝试恢复。想减小内存压力，可先保留 Smart Turn 或试听 MOSS。Windows 使用 Smart Turn。

## 第一次见面

1. **连接模型。** 跟随[首次向导](https://roverscode.github.io/NearMate/guide/first-run.html)配置 DeepSeek 和 Qwen。软件和内置语音免费，模型 API 需要自备，使用费由服务商收取。
2. **听听她的声音。** 检查设备，选择一款语音合成模型并试听。默认角色叫「火花」，可以单独更换角色卡、唤醒词、音色和 Live2D 形象。[Mac 语音与权限设置](MACOS.md)
3. **说第一句话。** 允许使用麦克风，说「你好火花，十分钟后提醒我休息」。也可以点击角色旁的聊天气泡打字。提醒在本次运行期间有效。

<details>
<summary>想让她读屏、处理文件或操作浏览器？</summary>

- **一起看屏幕**　把报错窗口放到前台，问「这个报错是什么意思？」。也可以直接拖入截图或文档，圈定想讨论的内容。Mac 读屏需要屏幕录制权限。
- **处理文件**　在「控制台 → 设置 → AI 与服务 → 后台工作」配置 Claude Code 兼容服务的地址、模型和凭据。可以让她转写录音、运行脚本、整理表格或生成文档。服务可能另行收费。
- **操作电脑与浏览器**　在技能库开启「电脑与浏览器操作」，按任务选择权限。网页任务使用独立的浏览器环境，需要在其中登录网站。请先检查权限请求，再决定是否授权。
- **看进度和结果**　在聊天窗口回答追问、调整目标，从结果卡查看交付文件。实时天气需要另配和风天气。

[配置后台工作与权限](https://roverscode.github.io/NearMate/guide/optional-services.html#background-work) · [查看常用快捷键](https://roverscode.github.io/NearMate/guide/chat-and-voice.html#shortcuts)

</details>

## 数据与记忆

语音识别和本地合成在电脑上运行。对话、选用的画面与材料会按功能需要发给你配置的模型或后台工作服务。退出后台会清除近期对话上下文和未确认的建议。

在 **控制台 → 设置 → 长期记忆** 管理当前角色的背景与偏好、近况、重要经历和相处方式。说“记住我不吃香菜”可直接保存。自动发现的建议要等你确认才保存。已确认内容按角色留在本机，可编辑、删除或导出。开启回忆时，相关条目会随问题发给当前聊天模型。

还可以单独开启 **在线提炼**。它会在后台把符合条件的对话片段、必要的助手提问和相关已确认资料交给已配置的 DeepSeek Flash，按用量计费。跨会话归纳也需在线处理。请勿输入凭证或敏感信息。主动关心默认关闭，每个事项还需单独允许。[查看使用说明](website/guide/chat-and-voice.html#memory)

开启在线提炼后，可单独控制 **改期时询问同步提醒**。如果五点的会议改到六点，系统会询问是否把原本提前十分钟的提醒从 16:50 调到 17:50。匹配在后台使用 Flash，只有确认后才修改。保存长期记忆与调整提醒分别确认。提醒在这次运行期间有效。

## 从源码开发

<details>
<summary>macOS 与 Windows 开发环境、测试和打包</summary>

在仓库根目录执行命令。准备 Node.js、pnpm 9.12.2 和 uv。项目使用 Python 3.12.13。

**Apple Silicon**　请先按 [Mac 开发指南](MACOS.md#开发与打包)准备系统依赖。

兼容的 Apple Silicon Mac 首次配置时预选 StreamVox 24k 实时版。可在 **设置 → 声音与语音** [切换实时版与原版](MACOS.md#实时版与原版切换)。两版均源自 Breeze TTS 2，仅限研究和非商业使用。已确认的角色音色保持原有选择。

```sh
pnpm macos:setup
pnpm dev
```

**Windows x64**　下例使用 CUDA。其他设备将第三条命令换成 `pnpm python:install:universal`。

```powershell
pnpm install --frozen-lockfile
pnpm python:venv
pnpm python:install
pnpm dev
```

源码启动时会校验约 2.3 GB 的[实时语音资源](installer/realtime-assets.json)，从魔搭的固定版本补齐缺失或损坏的文件。合成模型可在控制台单独选择。安装依赖后，可用 `pnpm backend:test` 和 `pnpm test` 运行测试。

[Windows 打包](installer/README.md) · [双端在线安装器](installer/online/README.md) · [官网开发与测试](website/scripts/README.md)

</details>

## 反馈与许可

[提交问题](https://github.com/RoversCode/NearMate/issues)时请附上系统、硬件、安装配置、复现步骤和报错。公开截图或日志前请移除密钥、私人路径和聊天内容。也可以加入 [QQ 体验群 1029360240](https://roverscode.github.io/NearMate/#community)，群名沿用 StreamPet。

NearMate 自有代码采用 [Apache-2.0](LICENSE)。Live2D 运行库、模型和素材等分别遵循各自的许可，详见[第三方声明](THIRD_PARTY_NOTICES.md)。

内置 Q 版大肥鱼是社区同人模型，与 DeepSeek 官方无关。模型及改编独立适用 **CC BY-NC-SA 4.0**，须保留署名、限非商业使用并以相同方式共享。商业使用需另获授权。请查看[来源与完整署名](desktop/src/renderer/public/live2d/resources/DeepSeekChibi/NOTICE.txt)。

<details>
<summary>支持项目</summary>

如果用着顺手，欢迎给 NearMate 点个 Star，或分享你最常对火花说的一句话。也可以通过微信请作者喝杯咖啡。赞赏完全自愿，不影响任何功能。

<img src="./website/assets/images/wechat-support.png" width="216" alt="微信自愿赞赏二维码">

</details>
