import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RuntimeInitializationGate } from "./RuntimeInitializationGate";
import { installConsoleControlWebSocketMock, resetConsoleAppTestEnvironment } from "@/test/consoleAppTestHarness";

const initial = {
  runtime_id: "d01f2fa6-8e4d-430f-8b72-4bc3d02051ec",
  operation_id: "88c655af-c333-4e30-b424-a1fb67794847",
  revision: 1, state: "initializing", phase: "input_models",
  message: "正在加载语音输入模型", retryable: false
};
const reply = (value: unknown) => new Response(JSON.stringify(value), { headers: { "Content-Type": "application/json" } });
let sockets: ReturnType<typeof installConsoleControlWebSocketMock>;
const emit = (payload: unknown) => sockets.forEach(socket => socket.emitMessage({ type: "runtime.initialization_changed", payload }));
const renderGate = () => render(<RuntimeInitializationGate><button>控制台操作</button></RuntimeInitializationGate>);
beforeEach(() => { sockets = installConsoleControlWebSocketMock(); });
afterEach(resetConsoleAppTestEnvironment);

describe("独立运行时初始化门禁", () => {
  it("同一输入阶段持续展示下载进度，资源准备失败后提供重试", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(initial)));
    renderGate();
    await screen.findByText(initial.message);
    await act(async () => emit({ ...initial, revision: 2, message: "正在准备语音模型（12/18），70%" }));
    expect(screen.getByText("正在准备语音模型（12/18），70%")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "控制台操作" })).toBeNull();
    await act(async () => emit({ ...initial, revision: 3, state: "failed", phase: "failed", retryable: true,
      message: "运行资源准备失败，请检查网络连接后重新初始化。" }));
    expect(screen.getByText("运行资源准备失败，请检查网络连接后重新初始化。")).toBeTruthy();
    expect(screen.getByRole("button", { name: "重新初始化" })).toBeTruthy();
  });

  it("显示真实阶段且不能关闭，完成后挂载业务页面", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(initial)));
    renderGate();
    const dialog = await screen.findByRole("dialog", { name: "正在初始化 NearMate" });
    expect(screen.getByText(initial.message)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "关闭" })).toBeNull();
    fireEvent.keyDown(dialog, { key: "Escape" });
    fireEvent.pointerDown(document.body);
    expect(screen.getByRole("dialog")).toBeTruthy();
    await act(async () => emit({ ...initial, revision: 2, phase: "assistant", message: "正在启动助手" }));
    expect(screen.getByText("正在启动助手")).toBeTruthy();
    await act(async () => emit({ ...initial, revision: 3, state: "ready", phase: "ready" }));
    await screen.findByRole("button", { name: "控制台操作" });
  });

  it("失败后保持阻断，重复点击只发送一次重试", async () => {
    const failed = { ...initial, state: "failed", phase: "failed", retryable: true };
    let finish!: (value: Response) => void;
    const fetchMock = vi.fn(async (url: string) => url.endsWith("/retry")
      ? new Promise<Response>(resolve => { finish = resolve; }) : reply(failed));
    vi.stubGlobal("fetch", fetchMock);
    renderGate();
    const button = await screen.findByRole("button", { name: "重新初始化" });
    fireEvent.click(button); fireEvent.click(button);
    expect(fetchMock.mock.calls.filter(([url]) => url === "/api/runtime/initialization/retry")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "控制台操作" })).toBeNull();
    await act(async () => finish(reply({ ...initial, revision: 2 })));
    await screen.findByRole("dialog", { name: "正在初始化 NearMate" });
  });

  it.each([false, true])("较早 HTTP 的完成或失败都不能覆盖新事件（失败：%s）", async fails => {
    let finish!: (value: Response) => void;
    let reject!: (error: Error) => void;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((resolve, fail) => { finish = resolve; reject = fail; })));
    renderGate();
    await act(async () => emit({ ...initial, revision: 3, phase: "media", message: "正在连接语音通道" }));
    await act(async () => fails ? reject(new Error("private network detail"))
      : finish(reply({ ...initial, revision: 2, state: "ready", phase: "ready" })));
    expect(screen.getByText("正在连接语音通道")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "控制台操作" })).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("Backend 重启从零接管，旧进程的迟到事件不能回退门禁", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(initial)));
    renderGate();
    await screen.findByRole("dialog");
    const restarted = { ...initial, runtime_id: "82f957d6-e169-41d6-8289-d36865a44747", revision: 0 };
    await act(async () => emit(restarted));
    await act(async () => emit({ ...initial, revision: 99, state: "ready", phase: "ready" }));
    expect(screen.queryByRole("button", { name: "控制台操作" })).toBeNull();
    await act(async () => emit({ ...restarted, revision: 1, state: "ready", phase: "ready" }));
    await screen.findByRole("button", { name: "控制台操作" });
    await act(async () => emit(restarted));
    expect(screen.getByRole("button", { name: "控制台操作" })).toBeTruthy();
  });

  it("读取断线保留真实阶段，错误提示允许重新读取", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(reply(initial)).mockRejectedValue(new Error("private detail"));
    vi.stubGlobal("fetch", fetchMock);
    renderGate();
    await screen.findByRole("dialog");
    await act(async () => window.dispatchEvent(new Event("focus")));
    await screen.findByText("暂时无法读取初始化进度，正在重新连接 NearMate 本地服务。");
    expect(screen.getByText(initial.message)).toBeTruthy();
    expect(screen.queryByText("private detail")).toBeNull();
    fetchMock.mockResolvedValue(reply({ ...initial, revision: 2, state: "ready", phase: "ready" }));
    fireEvent.click(screen.getByRole("button", { name: "重新读取进度" }));
    await screen.findByRole("button", { name: "控制台操作" });
  });

  it("idle 允许继续配置，后续必要重建立即卸载业务", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply({ ...initial, operation_id: null, state: "idle", phase: "idle" })));
    renderGate();
    await screen.findByRole("button", { name: "控制台操作" });
    await act(async () => emit({ ...initial, revision: 2 }));
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "控制台操作" })).toBeNull();
  });

  it("初始服务不可达时保持检查页，重连后才能开放配置", async () => {
    const fetchMock = vi.fn().mockRejectedValue(new TypeError("offline"));
    vi.stubGlobal("fetch", fetchMock);
    renderGate();
    await screen.findByRole("alert");
    expect(screen.queryByRole("button", { name: "控制台操作" })).toBeNull();
    fetchMock.mockResolvedValue(reply({ ...initial, operation_id: null, state: "idle", phase: "idle" }));
    fireEvent.click(screen.getByRole("button", { name: "重新连接" }));
    await screen.findByRole("button", { name: "控制台操作" });
  });

  it("连接正常时不轮询，断线期间每分钟兜底重取", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(async () => reply(initial));
    vi.stubGlobal("fetch", fetchMock);
    renderGate();
    await act(async () => { await Promise.resolve(); });
    await act(async () => sockets[0].emitOpen());
    const baseline = fetchMock.mock.calls.length;
    await act(async () => { vi.advanceTimersByTime(60000); await Promise.resolve(); });
    expect(fetchMock.mock.calls.length).toBe(baseline);
    await act(async () => sockets[0].emitClose());
    const afterDisconnect = fetchMock.mock.calls.length;
    await act(async () => { vi.advanceTimersByTime(60000); await Promise.resolve(); });
    expect(fetchMock.mock.calls.length).toBeGreaterThan(afterDisconnect);
    vi.useRealTimers();
  });

  it("失败态展示专属文案与排障外链，初始化中展示四阶段进度", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => reply(initial)));
    renderGate();
    await screen.findByRole("list", { name: "初始化阶段进度" });
    expect(screen.getByText("必要组件准备完成后会自动继续。")).toBeTruthy();

    await act(async () => emit({ ...initial, revision: 2, state: "failed", phase: "failed", retryable: false, message: "本地组件初始化失败" }));
    expect(screen.queryByText("必要组件准备完成后会自动继续。")).toBeNull();
    expect(screen.getByRole("link", { name: "查看常见问题与排查方法" })).toBeTruthy();
  });

  it("就绪后正常态不渲染空断线横幅，断线仅展示轻量顶部提醒且不卸载业务页面", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(reply({ ...initial, state: "ready", phase: "ready" }))
      .mockRejectedValue(new TypeError("offline"));
    vi.stubGlobal("fetch", fetchMock);
    renderGate();
    await screen.findByRole("button", { name: "控制台操作" });
    expect(screen.queryByRole("button", { name: "重新检查" })).toBeNull();

    await act(async () => sockets[0].emitClose());
    expect(await screen.findByText("暂时无法读取初始化进度，正在重新连接 NearMate 本地服务。")).toBeTruthy();
    expect(screen.getByRole("button", { name: "控制台操作" })).toBeTruthy();
  });

  it("外层壳层接管 ready 态断线提示时，正常上报 null、断线上报错误、恢复后重新上报 null", async () => {
    const onReadyConnectionErrorChange = vi.fn();
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(reply({ ...initial, state: "ready", phase: "ready" }))
      .mockRejectedValueOnce(new TypeError("offline"))
      .mockResolvedValue(reply({ ...initial, state: "ready", phase: "ready" }));
    vi.stubGlobal("fetch", fetchMock);
    render(
      <RuntimeInitializationGate onReadyConnectionErrorChange={onReadyConnectionErrorChange}>
        <button>控制台操作</button>
      </RuntimeInitializationGate>
    );
    await screen.findByRole("button", { name: "控制台操作" });
    expect(onReadyConnectionErrorChange).toHaveBeenLastCalledWith(null, expect.any(Function));

    vi.useFakeTimers();
    try {
      await act(async () => sockets[0].emitClose());
      expect(screen.queryByText("暂时无法读取初始化进度，正在重新连接 NearMate 本地服务。")).toBeNull();
      expect(onReadyConnectionErrorChange).toHaveBeenLastCalledWith(
        "暂时无法读取初始化进度，正在重新连接 NearMate 本地服务。",
        expect.any(Function)
      );

      // 等待退避重连建立新 WebSocket，并在新连接打开后触发恢复读取。
      await act(async () => {
        vi.advanceTimersByTime(1000);
        await Promise.resolve();
      });
      expect(sockets.length).toBeGreaterThan(1);
      await act(async () => {
        sockets[sockets.length - 1].emitOpen();
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(onReadyConnectionErrorChange).toHaveBeenLastCalledWith(null, expect.any(Function));
    } finally {
      vi.useRealTimers();
    }
  });

  it("断线期间发起的挂起读取在 WebSocket 推回相同版本快照后才失败时，不会误置回假重连态", async () => {
    const onReadyConnectionErrorChange = vi.fn();
    const readySnapshot = { ...initial, state: "ready" as const, phase: "ready" as const };
    let rejectDisconnectRead!: (reason: unknown) => void;
    let callCount = 0;
    const fetchMock = vi.fn(() => {
      callCount += 1;
      if (callCount === 1) {
        return Promise.resolve(reply(readySnapshot));
      }
      if (callCount === 2) {
        return new Promise<Response>((_resolve, reject) => {
          rejectDisconnectRead = reject;
        });
      }
      return Promise.resolve(reply(readySnapshot));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <RuntimeInitializationGate onReadyConnectionErrorChange={onReadyConnectionErrorChange}>
        <button>控制台操作</button>
      </RuntimeInitializationGate>
    );
    await screen.findByRole("button", { name: "控制台操作" });

    // 1. WebSocket 断线触发第二次 HTTP read（仍挂起未返回）。
    vi.useFakeTimers();
    try {
      await act(async () => sockets[0].emitClose());
      expect(callCount).toBe(2);

      // 2. 退避重连建立新 WebSocket 连接，并推回完全相同 (runtime_id, revision) 的 ready 快照。
      await act(async () => {
        vi.advanceTimersByTime(1000);
        await Promise.resolve();
      });
      expect(sockets.length).toBeGreaterThan(1);
      const reconnectedSocket = sockets[sockets.length - 1];
      await act(async () => {
        reconnectedSocket.emitOpen();
        reconnectedSocket.emitMessage({
          type: "runtime.initialization_changed",
          payload: readySnapshot
        });
      });
      expect(onReadyConnectionErrorChange).toHaveBeenLastCalledWith(null, expect.any(Function));

      // 3. 断线瞬间发出的旧 HTTP read 迟到报错，不能把已恢复的连接重新打回错误重连态。
      await act(async () => {
        rejectDisconnectRead(new TypeError("Failed to fetch"));
        await Promise.resolve();
        await Promise.resolve();
      });
      expect(onReadyConnectionErrorChange).toHaveBeenLastCalledWith(null, expect.any(Function));
      expect(callCount).toBe(3);
    } finally {
      vi.useRealTimers();
    }
  });
});
