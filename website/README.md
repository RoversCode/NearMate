<p align="center">
  <a href="https://roverscode.github.io/NearMate/"><img src="./assets/images/near-voice.svg" width="100%" alt="NearMate · 说错能改，打断能续。把明早六点的提醒改到七点。"></a>
</p>

<p align="center">
  <strong>叫声「你好火花」，桌面上多一个能接话、能看屏幕、也能处理文件的搭子。</strong>
</p>

<p align="center">
  <a href="https://github.com/RoversCode/NearMate/releases/download/v0.5.0/NearMate-0.5.0-Windows-x64.exe"><img src="./assets/images/download-windows.svg" width="164" alt="下载 Windows x64 安装器，238 KB"></a>
  <a href="https://github.com/RoversCode/NearMate/releases/download/v0.5.0/NearMate-0.5.0-macOS-arm64.zip"><img src="./assets/images/download-mac.svg" width="164" alt="下载 Apple Silicon Mac 安装器，291 KB"></a>
</p>

<p align="center">
  <a href="https://roverscode.github.io/NearMate/">官网</a> ·
  <a href="https://roverscode.github.io/NearMate/#film">▶ 实机演示</a> ·
  <a href="https://roverscode.github.io/NearMate/guide/">使用手册</a> ·
  <a href="https://github.com/RoversCode/NearMate">项目源码</a>
</p>

## 从一句话开始

- **「六点提醒我开会……不对，改成七点。」** 在执行前改口，只留七点的提醒。
- **「停。」「接着刚才说。」** 同一角色和会话里，10 分钟内能从打断处续听。要停下后台工作，请说「取消刚才那个任务」。
- **「我不吃香菜。」** 如果聊天窗口出现偏好建议，可以修改、确认或忽略。确认后才会写入长期记忆。

[![音频转为 MP3 后，从聊天窗口的结果卡取回文件。点击观看 NearMate 实机演示。](./assets/images/desktop-demo.jpg)](https://roverscode.github.io/NearMate/#film)

## 安装 v0.5.0

这一版优先识别完整语句。在 Apple Silicon Mac 上，可选用 VoxTurn 判断说话是否结束。判断超时时，Smart Turn 会接手当句，随后自动尝试恢复 VoxTurn。[查看接话设置和使用限制](./guide/chat-and-voice.html#turn-model)

Windows 10 / 11 x64 打开 EXE。Mac 需 Apple Silicon 和 macOS 26.2 或更高版本，解压 ZIP 后打开 NearMate Installer。显示下载量后倒计时 5 秒，自动开始，可暂停或切换方式。

Windows 通用版首次约 2.95 GB，有兼容 NVIDIA 显卡可选 CUDA 版，约 4.10 GB。Mac 首次约 2.98 GB。程序从 GitHub 下载，输入模型从魔搭补齐。遇到网络问题可选 GitHub 完整包或[手动下载分卷](https://roverscode.github.io/NearMate/#download)。

Windows 安装器未做发行者签名。Mac 版使用本地签名，未使用 Developer ID 签名或完成 Apple 公证。系统可能提示或阻止运行。[发行说明](https://github.com/RoversCode/NearMate/releases/tag/v0.5.0) · [SHA-256 校验文件](https://github.com/RoversCode/NearMate/releases/download/v0.5.0/SHA256SUMS.txt) · [安装排障](./guide/troubleshooting.html#installer)

## 第一次使用

跟随[首次向导](./guide/first-run.html)连接 DeepSeek 和 Qwen，检查设备，再下载语音合成模型并试听。处理文件或操作电脑需另行[配置后台工作](./guide/optional-services.html#background-work)。

软件和内置语音免费，模型服务需自备，可能按用量收费。对话、选用的屏幕和材料可能发给所配置的服务。已保存的长期记忆在本机按角色分开，启用时相关条目会随对话发送。[查看记忆设置](./guide/chat-and-voice.html#memory)

NearMate 自有代码采用 Apache-2.0，模型和其他素材各有许可。请阅读[第三方声明](https://github.com/RoversCode/NearMate/blob/main/THIRD_PARTY_NOTICES.md)和[大肥鱼模型署名](https://github.com/RoversCode/NearMate/blob/main/desktop/src/renderer/public/live2d/resources/DeepSeekChibi/NOTICE.txt)。

[加入 QQ 体验群 1029360240](https://roverscode.github.io/NearMate/#community) · [提交问题](https://github.com/RoversCode/NearMate/issues)。公开截图和日志前，请移除密钥、私人路径和聊天内容。
