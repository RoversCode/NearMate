# 同一条 Release 发布 Windows 与 Mac

应用源码在仓库根目录。官网和发行说明在 `website/`。安装器、分卷和程序组件只上传到 GitHub Releases。旧版本保留原标签和文件，避免破坏已下载的安装器所固定的摘要。

## 发布顺序

1. 从对应提交构建并实测 [Windows 通用版和 CUDA 版](../../installer/README.md)、[Apple Silicon 版](../../MACOS.md)及[两个在线入口](../../installer/online/README.md)。核对签名、公证和依赖许可，检查是否带入用户资料或开发凭据。涉及重新签名的文件需在最后一次签名后生成摘要和安装器。
2. 将所有入口、组件和完整分卷的 SHA-256 合并成一份 `SHA256SUMS.txt`。文件名按 ASCII 升序排列，每行是小写摘要、两个空格、原始文件名和 LF，包括最后一行。校验文件自身不列入其中。
3. 用[模板](TEMPLATE.md)编写 `v<版本号>.md`。在同名 Release 草稿中上传两端所有附件。将构建输出与 GitHub 的文件名、字节数和摘要逐个对照。回读附件，检查本地文件安装路径。
4. 确认公开范围后发布，检查页面没有残留草稿提示。匿名下载两个入口和校验文件，验证大文件的分段下载、断点续传与魔搭模型来源。正式发布和验收通过前，官网继续指向上一个正式版。
5. 更新 [release.json](../data/release.json)、根目录和网站的 README、安装说明与手册。确认系统要求、流量、签名状态、模型服务费用均符合本次产物。
6. 在 `website/` 运行 `npm test`、`npm run check` 和 `npm run build`。从 `dist/` 在仓库子路径预览桌面和手机，禁用 JavaScript 后再测一遍。
7. 将 `dev` 的变更通过 PR 合入 `main`，同步两个分支。待 GitHub Pages 部署完成后，核对线上版本、两个入口、三组离线分卷、校验链接与手册。

## 清单格式

使用 `schemaVersion: 2`。已发布清单包含下列字段。附件用统一的 `name`、`url`、`size`（字节）和 `sha256` 表示，来自本次已核验的 GitHub 附件。URL 必须是本仓库同版本的直接下载地址。

| 字段 | 来源 |
| --- | --- |
| `version`、`status`、`publishedAt` | 标签去掉开头的 v、`published`、正式发布时间的 UTC 日期 |
| `releaseUrl` | 正式版的 GitHub 页面 |
| `checksumsUrl`、`checksumsSha256` | SHA256SUMS.txt 的附件地址及该文件本身的 SHA-256 |
| `macosMinimum` | Mac 安装器内嵌清单的 `minimum` |
| `installers.windows`、`installers.macos` | 小安装器 EXE 和 ZIP |
| `profiles.<配置>.runtime` | 各平台的程序组件，网页只用其大小计算流量 |
| `profiles.<配置>.modelBytes` | 同一平台内嵌清单中所有输入模型的 `bytes` 总和，Windows 两种配置共用同一组 |
| `profiles.<配置>.assets` | 通用版 `universal` 与 `cuda` 先列 setup.exe 再列连续的 .bin。Mac 配置 `macos` 从 .dmg.001 依次排列 |

构建按清单还原校验文件并核对摘要。这能发现漏卷和错误摘要，不能替代下载验证、签名和真机验收。首次下载估算采用十进制 GB，不包含向导中另选的语音合成模型。

首次上线尚无正式版时，可使用下列最小清单。此时不提供任何安装器链接。

```json
{
  "schemaVersion": 2,
  "version": "0.4.0",
  "status": "pending",
  "releaseUrl": "https://github.com/RoversCode/NearMate/releases"
}
```
