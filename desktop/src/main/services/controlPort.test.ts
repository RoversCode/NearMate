import { createServer, type Server } from "node:net";
import { describe, expect, it } from "vitest";
import { resolveControlWebSocketUrl } from "../../shared/controlHttpUrl";
import { createPackagedBackendEnvironment } from "./backendEnvironment";
import { resolveNearMateRuntimeLayout } from "./runtimeLayout";

const host = "127.0.0.1";

function bind(server: Server, port: number): Promise<number> {
  return new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(port, host, () => resolve((server.address() as { port: number }).port));
  });
}

async function close(server: Server) {
  if (server.listening) await new Promise<void>(resolve => server.close(() => resolve()));
}

describe("安装版控制端口", () => {
  it("默认端口占用时保留原服务，不向原服务发请求，新端口交给后台独占", async () => {
    const { chooseAvailableControlUrl } = await import("./controlPort");
    let contacted = false;
    const other = createServer(socket => { contacted = true; socket.destroy(); });
    const backend = createServer();
    try {
      const busy = await bind(other, 0);
      const origin = await chooseAvailableControlUrl(`http://${host}:${busy}`);
      const selected = new URL(origin);
      expect(selected.hostname).toBe(host);
      expect(Number(selected.port)).toBeGreaterThan(0);
      expect(Number(selected.port)).not.toBe(busy);
      expect(await bind(backend, Number(selected.port))).toBe(Number(selected.port));
      expect(resolveControlWebSocketUrl(origin)).toBe(`ws://${host}:${selected.port}/ws/control`);
      expect(other.listening).toBe(true);
      expect(contacted).toBe(false);
    } finally {
      await close(other);
      await close(backend);
    }
  });

  it("空闲时沿用默认值，拒绝非本机地址", async () => {
    const { chooseAvailableControlUrl } = await import("./controlPort");
    const reserved = createServer();
    const port = await bind(reserved, 0);
    await close(reserved);
    const origin = `http://${host}:${port}`;
    expect(await chooseAvailableControlUrl(origin)).toBe(origin);
    await expect(chooseAvailableControlUrl("http://0.0.0.0:8123")).rejects.toThrow();
  });

  it.each(["macos", "universal", "cuda"] as const)("%s 后台读取的监听地址与桌面实际选择一致，不继承宿主的控制端口", profile => {
    const paths = resolveNearMateRuntimeLayout({ isPackaged: false, profile, repoRoot: "/tmp/fixture" });
    paths.manifestPath = "/tmp/fixture/runtime-manifest.json";
    const env = createPackagedBackendEnvironment(paths, "/tmp/profile", "http://127.0.0.1:58431", "test", {
      CONTROL_HOST: "0.0.0.0", CONTROL_PORT: "8765"
    });
    expect(env.CONTROL_PORT).toBe("58431");
    expect(env.CONTROL_HOST).toBe(host);
    expect(env.COMPANION_CONTROL_HTTP_URL).toBe("http://127.0.0.1:58431");
    expect(() => createPackagedBackendEnvironment(paths, "/tmp/profile", "http://127.0.0.1:0", "test")).toThrow();
    expect(() => createPackagedBackendEnvironment(paths, "/tmp/profile", "http://0.0.0.0:8123", "test")).toThrow();
  });
});
