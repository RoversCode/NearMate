import { createServer } from "node:net";
import { resolveControlHttpRootUrl } from "../../shared/controlHttpUrl";

/**
 * 仅在安装版没有指定控制地址时使用。通过尝试绑定检查端口，
 * 不向占用它的其他程序发送 HTTP 请求。最终仍由后台启动身份核验接管。
 */
export async function chooseAvailableControlUrl(preferred: string): Promise<string> {
  const origin = new URL(resolveControlHttpRootUrl(preferred));
  const host = origin.hostname === "[::1]" ? "::1" : origin.hostname;
  const probe = async (port: number) => {
    const server = createServer(socket => socket.destroy());
    try {
      await new Promise<void>((resolve, reject) => {
        server.once("error", reject);
        server.listen({ host, port, exclusive: true }, resolve);
      });
      const address = server.address();
      if (!address || typeof address === "string") throw new Error("无法确定本机控制端口");
      return address.port;
    } finally {
      if (server.listening) await new Promise<void>(resolve => server.close(() => resolve()));
    }
  };
  try {
    origin.port = String(await probe(Number(origin.port || 80)));
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== "EADDRINUSE") throw error;
    origin.port = String(await probe(0));
  }
  return origin.origin;
}
