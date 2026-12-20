const { execFileSync } = require("node:child_process");
const { mkdir, rm } = require("node:fs/promises");
const { resolve, join } = require("node:path");
const sharp = require("sharp");

async function main() {
  const directory = resolve(__dirname, "../dist-brand");
  const icons = join(directory, "NearMate.iconset");
  await mkdir(icons, { recursive: true });
  for (const points of [16, 32, 128, 256, 512]) {
    for (const scale of [1, 2]) {
      const size = points * scale;
      const filename = `icon_${points}x${points}${scale === 2 ? "@2x" : ""}.png`;
      await sharp(resolve(__dirname, "../../assets/icon.png"))
        .resize(size, size, { fit: "contain" }).ensureAlpha().png().toFile(join(icons, filename));
    }
  }
  execFileSync("/usr/bin/iconutil", ["--convert", "icns", icons, "--output", join(directory, "NearMate.icns")]);
  await rm(icons, { recursive: true, force: true });
}

main().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
