import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { createPackagedRuntimeEnvironment } from "./backendEnvironment";
import { resolveNearMateRuntimeLayout } from "./runtimeLayout";

describe("安装态私有工具环境", () => {
  it("Mac 隔离宿主 Python、密钥和动态库，私有工具优先并保留含空格的路径", () => {
    const layout = resolveNearMateRuntimeLayout({ isPackaged: false, profile: "macos", repoRoot: "/Apps/NearMate Test" });
    layout.pythonExe = join(layout.runtimeRoot, "python/bin/python3.12");
    layout.manifestPath = join(layout.runtimeRoot, "runtime-manifest.json");
    const profile = "/Users/fixture/Library/Application Support/NearMate";
    const environment = createPackagedRuntimeEnvironment(layout, profile, {
      HOME: "/Users/fixture", TMPDIR: "/tmp/near mate", DYLD_LIBRARY_PATH: "/untrusted",
      PATH: "/untrusted", PYTHONPATH: "/untrusted", ANTHROPIC_API_KEY: "fixture"
    });
    expect(environment.NEARMATE_RUNTIME_PROFILE).toBe("macos");
    expect(environment.HOME).toBe("/Users/fixture");
    expect(environment.TMPDIR).toBe("/tmp/near mate");
    expect(environment.STREAMVOX_HOME).toBe(join(profile, "streamvox"));
    expect(environment.NUMBA_CACHE_DIR).toBe(join(profile, "cache", "numba"));
    expect(environment.PATH).toContain(join(layout.runtimeRoot, "tools/ffmpeg/bin"));
    expect(environment.PATH).toContain(":/usr/bin:/bin:");
    expect(environment.PATH).not.toContain("untrusted");
    for (const key of ["PYTHONPATH", "DYLD_LIBRARY_PATH", "ANTHROPIC_API_KEY", "SystemDrive", "CLAUDE_CODE_GIT_BASH_PATH"]) {
      expect(environment[key]).toBeUndefined();
    }
  });

  it.each([
    { base: { SystemRoot: "D:\\Windows", SystemDrive: "D:", ANTHROPIC_API_KEY: "fixture" }, expectedSystemDrive: "D:" },
    { base: { sYsTeMrOoT: "E:\\Windows", sYsTeMdRiVe: "E:" }, expectedSystemDrive: "E:" },
    { base: { SystemRoot: "F:\\Windows" }, expectedSystemDrive: "F:" }
  ])("保留或补齐系统盘 $expectedSystemDrive，避免 Windows 缓存写进安装目录", ({ base, expectedSystemDrive }) => {
    const layout = resolveNearMateRuntimeLayout({ isPackaged: false, profile: "cuda", repoRoot: "G:\\fixture" });
    layout.manifestPath = join(layout.runtimeRoot, "runtime-manifest.json");
    const environment = createPackagedRuntimeEnvironment(layout, "G:\\user-data", base);

    expect(environment.SystemDrive).toBe(expectedSystemDrive);
    expect(environment.ANTHROPIC_API_KEY).toBeUndefined();
  });

  it("媒体 Skill 与后台子进程共用随包 FFmpeg，宿主 PATH 不影响选择", () => {
    const layout = resolveNearMateRuntimeLayout({ isPackaged: false, profile: "cuda", repoRoot: "G:\\fixture" });
    layout.manifestPath = join(layout.runtimeRoot, "runtime-manifest.json");
    const base = { SystemRoot: "C:\\Windows", PATH: "C:\\untrusted-tools" };
    const environment = createPackagedRuntimeEnvironment(layout, "G:\\user-data", base);

    expect(environment.PATH?.split(";")).toContain(join(layout.runtimeRoot, "tools", "ffmpeg", "bin"));
    expect(environment.PATH).not.toContain("C:\\untrusted-tools");
    expect(base.PATH).toBe("C:\\untrusted-tools");
  });
});
