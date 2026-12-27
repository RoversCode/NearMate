import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import {
  createBootstrapStatusPayload,
  createConsoleFetchMock,
  installConsoleControlWebSocketMock,
  resetConsoleAppTestEnvironment
} from "../../test/consoleAppTestHarness";
import { createTtsTaskFixture, ttsModelsFixture } from "../../test/ttsSetupFixtures";

vi.mock("../runtime-initialization/RuntimeInitializationGate", () => ({
  RuntimeInitializationGate: ({ children }: { children: import("react").ReactNode }) => children
}));
afterEach(resetConsoleAppTestEnvironment);

const live = "breeze-tts-2-realtime-apple";
const original = "breeze-tts-2-gguf";
function setup(id: string, available = true, installed = true, simulateStatus = false, measure = false) {
  let reads = 0;
  const sockets = installConsoleControlWebSocketMock();
  let pending: string | null = null;
  const fallback = createConsoleFetchMock();
  const requests: string[] = [];
  const status = createBootstrapStatusPayload(true);
  status.voice.model_id = id;
  const models = [
    {
      ...ttsModelsFixture[0],
      model_id: live,
      display_name: "StreamVox 24k 实时版（源自 Breeze TTS 2）",
      local_state: installed ? "downloaded" : "not_downloaded",
      is_default: true
    },
    {
      ...ttsModelsFixture[0],
      model_id: original,
      display_name: "StreamVox 24k 原版（源自 Breeze TTS 2）",
      local_state: "downloaded"
    },
    ...ttsModelsFixture
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const json = (data: unknown) => new Response(JSON.stringify(data));
      if (url.endsWith("/api/bootstrap/status")) return json(status);
      if (url.endsWith("/tts/models")) {
        reads++;
        const timing =
          reads === 1
            ? { source: "reference", samples: 36, supported: true, onset_ms: 110, rtf: 0.7125, hot_packet_ms: 89 }
            : { source: "session", samples: 3, supported: false, onset_ms: 6993, rtf: 3.1494 };
        const catalog = measure
          ? models.map((model) =>
              model.model_id === live
                ? {
                    ...model,
                    realtime: { ...timing, device: "Apple M5 · 16 GB", same_hardware: true, interruptions: 0 }
                  }
                : model
            )
          : models;
        return json({
          provider: "local_streamvox",
          models: available ? catalog : catalog.slice(1),
          configured_model: pending ?? status.voice.model_id
        });
      }
      if (url.endsWith("/tts/configuration"))
        return json({
          confirmed: true,
          selection: { llama_backend: "metal", onnx_provider: "cpu" },
          capabilities: null,
          model_directory: "/tmp/release"
        });
      const waiting = () =>
        createTtsTaskFixture({
          model_id: pending,
          task_id: "draft",
          phase: "awaiting_confirmation",
          can_confirm: true,
          can_cancel: true
        });
      if (url.endsWith("/tts/tasks/draft/preview")) return new Response(new Blob(["preview"], { type: "audio/wav" }));
      if (url.endsWith("/tts/tasks/draft/confirm") && pending) {
        status.voice.model_id = pending;
        pending = null;
        return json(status);
      }
      if (url.endsWith("/tts/status") && pending) return json(waiting());
      if (url.endsWith("/tts/status"))
        return json(createTtsTaskFixture({ phase: "ready", model_id: id, is_ready: true }));
      if (url.endsWith("/tts/downloads") && init?.method === "POST") {
        const model = JSON.parse(String(init?.body)).model_id;
        requests.push("download " + model);
        models[0].local_state = "downloaded";
        return json(createTtsTaskFixture({ model_id: model, phase: "completed", task_id: "install" }));
      }
      if (url.endsWith("/tts/tasks") && init?.method === "POST") {
        const model = JSON.parse(String(init?.body)).model_id;
        requests.push(model);
        if (simulateStatus) {
          pending = model;
          sockets[0].emitMessage({
            type: "bootstrap.status_changed",
            payload: {
              ...status,
              is_initialized: false,
              voice: {
                ...status.voice,
                model_id: model,
                is_ready: false,
                phase: "awaiting_confirmation",
                has_confirmed_voice: true
              }
            }
          });
          return json(waiting());
        }
        return json(createTtsTaskFixture({ model_id: model, phase: "prepare_voice", task_id: "draft" }));
      }
      return fallback(input, init);
    })
  );
  render(<App />);
  return requests;
}

describe("设置中的实时语音合成选择", () => {
  it.each([
    [live, "原版", original],
    [original, "实时版", live]
  ])("从 %s 可以在声音设置里直接试听另一版", async (from, label, target) => {
    const calls = setup(from);
    fireEvent.click(await screen.findByRole("tab", { name: "声音与语音" }));
    const radio = (await screen.findByRole("radio", { name: new RegExp(label) })) as HTMLInputElement;
    expect(radio.checked).toBe(false);
    fireEvent.click(radio);
    expect(calls).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "准备并试听所选版本" }));
    await waitFor(() => expect(calls).toEqual([target]));
  });
  it("下载期间沿用现有模型，下载完成后由用户启动试听", async () => {
    const calls = setup(ttsModelsFixture[0].model_id, true, false);
    fireEvent.click(await screen.findByRole("tab", { name: "声音与语音" }));
    expect(((await screen.findByRole("radio", { name: /实时版/ })) as HTMLInputElement).checked).toBe(true);
    expect(calls).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "下载所选版本" }));
    const prepare = await screen.findByRole("button", { name: "准备并试听所选版本" });
    expect(calls).toEqual(["download " + live]);
    fireEvent.click(prepare);
    await waitFor(() => expect(calls).toEqual(["download " + live, live]));
  });
  it("收到暂停助手通知后仍在原设置完成确认，其他页保持锁定，确认后恢复", async () => {
    const oldCreate = URL.createObjectURL;
    const oldRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn(() => "blob:test-voice");
    URL.revokeObjectURL = vi.fn();
    try {
      setup(original, true, true, true);
      fireEvent.click(await screen.findByRole("tab", { name: "声音与语音" }));
      fireEvent.click(await screen.findByRole("radio", { name: /实时版/ }));
      fireEvent.click(screen.getByRole("button", { name: "准备并试听所选版本" }));
      const audio = await screen.findByLabelText("角色语音试听");
      expect(screen.getByRole("group", { name: "StreamVox 24k 版本" })).toBeTruthy();
      expect(screen.queryByRole("tablist", { name: "设置分类" })).toBeNull();
      expect(screen.getByText("完成语音切换与试听确认后，可继续使用其他页面。")).toBeTruthy();
      const confirm = screen.getByRole("button", { name: "确认并使用这套音色" }) as HTMLButtonElement;
      expect(confirm.disabled).toBe(true);
      fireEvent.ended(audio);
      fireEvent.click(confirm);
      expect(await screen.findByRole("button", { name: "正在使用所选版本" })).toBeTruthy();
      expect(screen.getByRole("tab", { name: "声音与语音" }).getAttribute("aria-selected")).toBe("true");
      expect(screen.queryByText("完成语音切换与试听确认后，可继续使用其他页面。")).toBeNull();
    } finally {
      URL.createObjectURL = oldCreate;
      URL.revokeObjectURL = oldRevoke;
    }
  });
  it("在声音设置区分参考表现与本次负载，刷新不会下载或打断语音", async () => {
    const requests = setup(live, true, true, false, true);
    fireEvent.click(await screen.findByRole("tab", { name: "声音与语音" }));
    fireEvent.click(await screen.findByText("查看所选版本的合成表现"));
    expect(screen.getByText(/同型号实测/)).toBeTruthy();
    expect(screen.getByText("预计首响 110 ms")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "刷新合成表现" }));
    expect(await screen.findByText(/本次会话的合成速度低于播放速度/)).toBeTruthy();
    expect(screen.getByText(/持续 RTF 3.15/)).toBeTruthy();
    expect(screen.getByText("预计首响 6993 ms")).toBeTruthy();
    expect(screen.queryByText("预计首响 110 ms")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: /原版/ }));
    expect(screen.queryByText("预计首响 6993 ms")).toBeNull();
    expect(requests).toEqual([]);
  });
  it("缺少特化模型的机器不显示切换面板", async () => {
    setup(original, false);
    fireEvent.click(await screen.findByRole("tab", { name: "声音与语音" }));
    await screen.findByRole("tabpanel", { name: "声音与语音" });
    expect(screen.queryByRole("group", { name: "StreamVox 24k 版本" })).toBeNull();
  });
});
