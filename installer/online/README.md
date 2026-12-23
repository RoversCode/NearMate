# NearMate 在线安装器

一条 GitHub Release 提供两个入口。Windows x64 下载 `NearMate-0.4.0-Windows-x64.exe`。Apple Silicon 下载 `NearMate-0.4.0-macOS-arm64.zip`，解压后打开 NearMate Installer。主程序、输入模型和运行库都在打开入口后准备。首次使用时再选语音合成模型。

## 选择下载方式

启动后显示本次最多需要下载的数据量，5 秒后自动开始。选择“暂不下载”、切换配置或选择本地文件都会停止倒计时。Windows 默认通用版，可改选 CUDA。切换后请点一次下载按钮。下载中可以暂停或关闭。下一次会检查已有文件，从实际写入的位置继续。

| 配置 | GitHub 程序组件 | 魔搭输入模型 | 首次合计 | 可改选的 GitHub 完整包 |
| --- | ---: | ---: | ---: | ---: |
| macOS 26.2+ · Apple Silicon | 0.66 GB | 2.32 GB | 2.98 GB | 2.50 GB |
| Windows x64 · 通用版 | 0.63 GB | 2.32 GB | 2.95 GB | 2.27 GB |
| Windows x64 · CUDA | 1.78 GB | 2.32 GB | 4.10 GB | 3.42 GB |

表中使用十进制 GB，按 v0.4.0 文件大小四舍五入，不含可选的合成模型。默认方式减少 GitHub 流量。完整包统一压缩，首次总流量更少。两条路径都会用到 GitHub，网络完全无法访问 GitHub 时，可在其他设备下载文件后复制到本机。

- **默认方式** 从 GitHub Releases 取当前平台的程序组件。从 [NearMate](https://www.modelscope.cn/models/ChengHee/NearMate) 与 [Apple Silicon ASR](https://www.modelscope.cn/models/ChengHee/StreamVox-Qwen3-ASR-0.6B-Apple) 的固定提交补齐输入模型。Windows 两种配置共用模型缓存。安装器只读检查默认安装位置的模型，校验通过的文件直接复用。不会读取角色、聊天记录或密钥。
- **完整包** 勾选“使用 GitHub 完整包”可跳过魔搭。下载途中切换方式会重新准备另一套文件，可能增加总流量。
- **本地文件** 把所选版本的程序组件或全套完整分卷放在同一文件夹，点“本地文件”选择该目录。存在全套分卷时优先离线安装。只有程序组件时会联网补齐模型。请保留文件原名，勿提前解压程序组件 ZIP。
- **交接** Windows 在文件齐全后打开 Inno 安装向导。Mac 会在访达中显示已组装的 NearMate 或打开完整镜像，按提示将应用拖到“应用程序”。替换前先退出旧版，并确认替换的是原安装位置。

| 平台 | 只带程序组件，模型可在线补齐 | 完全离线准备安装文件 |
| --- | --- | --- |
| Mac | `NearMate-v0.4.0-macos-runtime.zip` | `NearMate-v0.4.0-macos-arm64.dmg.001` 和 `.002` |
| Windows | `NearMate-<profile>-runtime.exe` | `NearMate-<profile>-setup.exe` 及其全部 `-1.bin`、`-2.bin` 分卷 |

`<profile>` 对应 `universal` 或 `cuda`。程序组件由小安装器处理。完整版 Windows 分卷也支持沿用传统手工安装。Mac 入口及应用当前使用本地签名，未完成 Developer ID 签名与公证。Windows 安装器未做发行者签名。若系统阻止运行，请等待已签名的发行版。SHA-256 用于检查文件内容，无法证明小安装器自身的发行者身份。

## 校验与缓存

入口内嵌版本、文件名、长度和 SHA-256。所有远端地址来自构建时的固定清单。下载时仅接受官方 HTTPS 来源和相应 CDN，核对续传偏移。服务器回传完整文件时从头写该文件。下载失败自动重试两次，校验失败不交接安装。已完成的文件再次使用前会重新核验。

- Windows 将缓存放在 `%LOCALAPPDATA%\NearMateInstaller\<版本>\`。程序和模型在独立目录校验，下载的安装程序还会经过 Windows 附件服务。Inno 在清理以前的发行文件前检查所有外部模型，复制时再次校验。
- Mac 将缓存放在 `~/Library/Caches/com.nearmate.installer/v<版本>/`。只把模型放进临时副本，验证原始入口摘要与应用深层签名后再交给访达。完整包路径逐卷验证，合并后另查整份 DMG 的摘要。
- 如需释放空间，请等安装结束并退出安装器，Mac 需先推出镜像。删除当前版本的安装缓存会丢失断点和已下载的安装文件。不要清理应用数据目录或自定义模型库。

## 构建和验收

从仓库根目录运行。每个平台输出到新的空路径。先构建并验收原有完整包，确认目标版本与仓库根目录 `package.json` 一致。安装器的构建脚本不会创建标签、上传文件或发布 Release。

### macOS

使用 Apple Silicon 机器，按 [Mac 构建说明](../../MACOS.md) 完成签名应用、品牌图标和运行时检查。准备只读完整镜像及相邻 `.dmg.sha256`。校验文件使用小写 SHA-256、两个空格和原始文件名。

```sh
.venv/bin/python -m pytest installer/online/tests -q
.venv/bin/python -m installer.online.build macos \
  --image dist/macos-arm64/NearMate-v0.4.0-macos-arm64.dmg \
  --output dist/online-mac
.venv/bin/python -m installer.online.tests.check_payload dist/online-mac macos .artifacts/mac-full
.venv/bin/python -m installer.online.tests.check_payload dist/online-mac macos .artifacts/mac-models --models
```

构建从只读镜像读取真实最低系统版本，核对签名与 Apple 模型固定版本。程序 ZIP 只含 `Contents` 内的文件，跳过清单内 23 项模型资源。完整 DMG 切为小于 2 GiB 的附件。后续如使用 Developer ID 签名和 Apple 公证，应在签名与公证后重新生成受影响文件的摘要和入口，使用独立的版本号发布。

### Windows

需要 [Windows 构建环境](../README.md)、支持外部文件 Hash 校验的 Inno Setup 6 和 .NET Framework 4.8 的 C# 编译器。先按 Windows 说明完成两个配置的完整构建。以下验收会实际安装及卸载，使用没有安装 NearMate 的测试机，保持每次串行执行。

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -m pytest installer/online/tests -q
foreach ($p in 'universal', 'cuda') {
    .\installer\tests\install_setup.Tests.ps1 -Profile $p -VerificationRoot .artifacts\accepted
    .\installer\compile_setup.ps1 -Profile $p -Online
}
& $python -m installer.online.build windows --installers installer/Output --verification .artifacts/accepted --components installer/Output/online --output dist/online-win
foreach ($p in 'universal', 'cuda') {
    & $python -m installer.online.tests.check_payload dist/online-win $p ".artifacts/full-$p"
    & $python -m installer.online.tests.check_payload dist/online-win $p ".artifacts/models-$p" --models
    $sha = (Get-Content -Raw "installer/Output/online/$p/runtime.sha256").Trim()
    .\installer\tests\install_setup.Tests.ps1 -Profile $p -OnlineDirectory ".artifacts/models-$p/download" -RuntimeSHA256 $sha -VerificationRoot .artifacts\accepted
}
```

`check_payload` 使用回环服务器提供刚构建的程序或完整分卷，强制中断、续传后再运行一次检查缓存。加 `--models` 时会真实访问魔搭。可再加 `--installed-models <ckpt>` 验证复用整套模型，或在 Windows 用 `--switch-from <另一配置的下载目录>` 检查切换配置后原文件未被改写。各轮工作路径需独立。

## 发行

从两个平台各自的 `assets/` 收集入口与对应组件，合并旁边的 `SHA256SUMS.txt`，先核对本地文件，再上传至同一个以 `v<版本>` 命名的 Release 草稿。清单、源代码片段、临时缓存、验收数据和签名材料都不要上传成发布附件。先对照服务器端大小与摘要，再用下载回来的文件走查。草稿阶段公开地址不可用，测试人员可使用“本地文件”。正式发布后复测两个公网入口，验收成功后再更新官网。
