const repository = "https://github.com/RoversCode/NearMate";
const profileNames = ["universal", "cuda", "macos"];
const digest = /^[a-f0-9]{64}$/;
const isSize = n => Number.isSafeInteger(n) && n > 0;

function hasKeys(value, keys) {
  return value && typeof value === "object" && Object.keys(value).length === keys.length &&
    keys.every(key => Object.hasOwn(value, key));
}

/** 只接受同一正式版的两个小安装器、三个程序组件及各自连续的完整分卷。 */
export function validateReleaseManifest(value) {
  if (value?.schemaVersion !== 2 || typeof value.version !== "string" ||
      !/^\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?$/.test(value.version)) {
    throw new Error("发行清单应使用 schemaVersion 2 和有效的版本号。");
  }
  if (value.status === "pending") {
    if (value.releaseUrl !== repository + "/releases" ||
        !hasKeys(value, ["schemaVersion", "version", "status", "releaseUrl"])) {
      throw new Error("待发布清单只能提供本仓库的 Releases 入口。");
    }
    return value;
  }

  const tag = "v" + value.version;
  const base = `${repository}/releases/download/${tag}/`;
  if (value.status !== "published" || value.releaseUrl !== repository + "/releases/tag/" + tag ||
      value.checksumsUrl !== base + "SHA256SUMS.txt" || typeof value.checksumsSha256 !== "string" ||
      !digest.test(value.checksumsSha256)) {
    throw new Error("发行状态、版本或校验文件无效。");
  }
  const date = value.publishedAt;
  if (typeof date !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(date) ||
      Number.isNaN(Date.parse(date)) || new Date(date).toISOString().slice(0, 10) !== date) {
    throw new Error("发布日期必须采用 YYYY-MM-DD 格式。");
  }
  if (typeof value.macosMinimum !== "string" || !/^\d+\.\d+(?:\.\d+)?$/.test(value.macosMinimum)) {
    throw new Error("Mac 最低系统版本无效。");
  }
  if (!hasKeys(value.installers, ["windows", "macos"]) || !hasKeys(value.profiles, profileNames)) {
    throw new Error("清单必须包含 Windows、Mac 两个入口和三个下载配置。");
  }

  function verify(asset, expected) {
    if (asset?.name !== expected || asset.url !== base + expected || !isSize(asset.size) ||
        typeof asset.sha256 !== "string" || !digest.test(asset.sha256)) {
      throw new Error(`附件 ${expected} 的文件名、地址、大小或摘要无效。`);
    }
  }
  verify(value.installers.windows, `NearMate-${value.version}-Windows-x64.exe`);
  verify(value.installers.macos, `NearMate-${value.version}-macOS-arm64.zip`);
  for (const name of profileNames) {
    const mac = name === "macos";
    const prefix = mac ? `NearMate-${tag}-macos` : `NearMate-${name}`;
    const profile = value.profiles[name];
    if (!isSize(profile?.modelBytes)) throw new Error(`${name} 缺少有效的模型大小。`);
    verify(profile.runtime, prefix + (mac ? "-runtime.zip" : "-runtime.exe"));
    if (!isSize(profile.runtime.size + profile.modelBytes)) {
      throw new Error(`${name} 程序与模型的合计大小无效。`);
    }
    const files = profile.assets;
    if (!Array.isArray(files) || files.length < (mac ? 1 : 2)) {
      throw new Error(`${name} 的安装分卷不完整。`);
    }
    // Windows 先放 Inno 安装程序，之后是从 1 开始的分卷。Mac 直接从 .001 开始。
    if (!mac) verify(files[0], prefix + "-setup.exe");
    const volumes = mac ? files : files.slice(1);
    for (const [index, file] of volumes.entries()) {
      const suffix = mac ? "-arm64.dmg." + String(index + 1).padStart(3, "0") : `-setup-${index + 1}.bin`;
      verify(file, prefix + suffix);
    }
    if (!isSize(files.reduce((total, file) => total + file.size, 0))) {
      throw new Error(`${name} 分卷总大小无效。`);
    }
  }
  if (value.profiles.universal.modelBytes !== value.profiles.cuda.modelBytes) {
    throw new Error("Windows 的两种配置使用同一组输入模型。");
  }
  return value;
}

/** 安装器与发布说明均使用十进制 KB、MB、GB。 */
export function formatFileSize(bytes) {
  if (bytes < 1e6) return Math.round(bytes / 1000) + " KB";
  if (bytes < 1e9) return (bytes / 1e6).toFixed(2) + " MB";
  return (bytes / 1e9).toFixed(2) + " GB";
}
