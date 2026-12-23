import { createHash } from "node:crypto";
import { formatFileSize, validateReleaseManifest } from "../assets/js/release-manifest.js";

// 重建官方 SHA256SUMS.txt（按附件名排序，LF 结尾）。仅检查连续编号发现不了缺失的最后一卷。
function checkDigests(release) {
  const files = [
    ...Object.values(release.installers),
    ...Object.values(release.profiles).flatMap(p => [p.runtime, ...p.assets]),
  ];
  // 不用 localeCompare，以免不同机器的大小写排序与发布文件不同。
  const lines = files
    .sort((a, b) => a.name < b.name ? -1 : a.name > b.name ? 1 : 0)
    .map(file => file.sha256 + "  " + file.name + "\n");
  if (createHash("sha256").update(lines.join("")).digest("hex") !== release.checksumsSha256) {
    throw new Error("附件列表或摘要与本次发布的 SHA256SUMS.txt 不一致。");
  }
}

const icons = {
  windows: '<svg aria-hidden="true" viewBox="0 0 20 20"><path d="M2 3.5 9 2.5v7H2zm8-1.2L18 1v8.5h-8zM2 10.5h7v7l-7-1zm8 0h8V19l-8-1.2z"/></svg>',
  macos: '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M12 17v4M8 21h8M2 14h20"/></svg>',
};

function button(platform, file, compact = false) {
  const windows = platform === "windows";
  const name = windows ? "Windows" : "Mac";
  const meta = compact ? "" : `<span>${windows ? "EXE" : "ZIP"} · ${formatFileSize(file.size)}</span>`;
  return `<a class="button ${windows ? "button-primary" : "button-mac"}" data-installer="${platform}" href="${file.url}" aria-label="下载 ${name} 安装器，${formatFileSize(file.size)}">
    ${icons[platform]}下载 ${name} 版${meta}</a>`;
}

function volumes(label, profile, instructions) {
  const total = profile.assets.reduce((sum, file) => sum + file.size, 0);
  const links = profile.assets.map(file => `
    <li><a class="asset-download" href="${file.url}">
      <span class="asset-name">${file.name}</span>
      <span class="asset-meta">${formatFileSize(file.size)} <span>下载 ↓</span></span>
    </a></li>`).join("");
  return `<details class="volume-group">
    <summary>${label}<span>${profile.assets.length} 个文件 · ${formatFileSize(total)}</span></summary>
    <p>${instructions}</p><ul class="asset-list">${links}</ul>
  </details>`;
}

/** 构建时生成静态下载区。所有插入的文件名、URL、版本与日期均已严格校验。 */
export function renderRelease(html, release) {
  validateReleaseManifest(release);
  if (release.status === "pending") {
    return html.replace("<!-- release:minimum -->", "")
      .replace("<!-- release:actions -->", '<a class="button button-primary" href="#download">查看版本</a>')
      .replace("<!-- release:version -->", '<span class="version-badge">发布准备中</span>')
      .replace("<!-- release:files -->", `<p>安装文件还在准备中。<a href="${release.releaseUrl}">查看 GitHub Releases</a></p>`);
  }

  checkDigests(release);
  const { windows, macos } = release.installers;
  const { universal, cuda, macos: mac } = release.profiles;
  const version = release.version.replace(/-rebuild\.\d+$/, " 安装修复版");
  const online = profile => formatFileSize(profile.modelBytes + profile.runtime.size);
  const winHelp = "下载本组全部文件，保留文件名，放到同一文件夹，运行 setup.exe 结尾的安装程序。";
  const slots = {
    minimum: ` · macOS ${release.macosMinimum}+`,
    actions: button("windows", windows, true) + button("macos", macos, true),
    version: `<a class="version-badge" href="${release.releaseUrl}">v${version} · ${release.publishedAt} ↗</a>`,
    files: `
      <p class="install-intro">先下载一个小安装器。打开后会显示下载量，<strong>5 秒后自动开始</strong>，可暂停或切换下载方式。</p>
      <div class="download-content">
        <article class="platform">
          <h3>Windows <span>10 / 11 · x64</span></h3>
          <p>默认通用版，首次约 ${online(universal)}。有兼容的 NVIDIA 显卡可改选 CUDA，约 ${online(cuda)}。</p>
          ${button("windows", windows)}
        </article>
        <article class="platform">
          <h3>Mac <span>Apple Silicon · macOS ${release.macosMinimum}+</span></h3>
          <p>解压后打开 NearMate Installer，首次约 ${online(mac)}。准备完成后，将 NearMate 拖入“应用程序”。</p>
          ${button("macos", macos)}
        </article>
      </div>
      <p class="install-note">程序来自 GitHub，输入模型从魔搭补齐。魔搭连接不稳可选「使用 GitHub 完整包」。首次设置时另选语音合成模型。</p>
      <p class="install-note"><strong>签名提示</strong>　Windows 安装器没有发行者签名。Mac 版仅有本地签名，未经 Developer ID 签名与 Apple 公证。系统可能提示或阻止运行。</p>
      <div class="download-links">
        <a href="${release.checksumsUrl}">SHA-256 校验文件 ↓</a>
        <a href="./guide/#before-install">安装指南 →</a>
        <a href="${release.releaseUrl}">更新说明 ↗</a>
      </div>
      <details class="offline">
        <summary>需要离线安装？手动下载完整分卷</summary>
        <p>只选一组，勿混用不同版本或配置。校验文件可用于确认内容完整，不能证明发行者身份。</p>
        ${volumes("Windows 通用版", universal, winHelp)}
        ${volumes("Windows CUDA 版", cuda, winHelp)}
        ${volumes("Mac · Apple Silicon", mac, "另需上方 Mac 安装器。把所有分卷放进同一文件夹，在安装器中点「本地文件」并选择该文件夹。")}
      </details>`,
  };
  for (const [key, contents] of Object.entries(slots)) {
    const marker = `<!-- release:${key} -->`;
    if (html.split(marker).length !== 2) throw new Error(`首页需要且只允许一个 ${marker}。`);
    html = html.replace(marker, contents);
  }
  return html;
}
