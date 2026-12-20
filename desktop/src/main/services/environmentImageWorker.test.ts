import { describe, expect, it, vi } from "vitest";
import sharp from "sharp";

const port = vi.hoisted(() => ({
  on: vi.fn(), postMessage: vi.fn()
}));
vi.mock("node:worker_threads", () => ({ parentPort: port }));

describe("截图编码", () => {
  it("Retina 实际像素超过后端限制时缩放完整 BGRA 画面并保留颜色", async () => {
    await import("./environmentImageWorker");
    const width = 1920, height = 1080;
    const bitmap = new ArrayBuffer(width * height * 4);
    const pixels = new Uint32Array(bitmap);
    pixels.fill(0xffff0000, 0, pixels.length / 2);
    pixels.fill(0xff0000ff, pixels.length / 2);
    const result = new Promise<{ bytes: ArrayBuffer }>(resolve => { port.postMessage.mockImplementationOnce(resolve); });
    port.on.mock.calls[0][1]({ requestId: 1, width, height, bitmap });
    const { bytes } = await result;
    const { data, info } = await sharp(Buffer.from(bytes)).raw().toBuffer({ resolveWithObject: true });
    expect(info).toMatchObject({ width: 1600, height: 900, channels: 4 });
    expect([...data.subarray(0, 4)]).toEqual([255, 0, 0, 255]);
    expect([...data.subarray(-4)]).toEqual([0, 0, 255, 255]);
  });
});
