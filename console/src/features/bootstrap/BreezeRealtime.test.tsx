import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { parseTtsModelCatalog } from "../../api/contracts/ttsSetup";
import { createBootstrapStatusPayload } from "../../test/consoleAppTestHarness";
import { createTtsTaskFixture, ttsModelsFixture } from "../../test/ttsSetupFixtures";
import { getStreamVoxModelDisplayName } from "../streamvox/streamVoxModelOptions";
import { BootstrapModelStep } from "./BootstrapVoiceStep";
import { TtsSetupPanel } from "./TtsSetupPanel";
import { useTtsSetupController } from "./useTtsSetupController";

const realtime = "breeze-tts-2-realtime-apple";
const original = "breeze-tts-2-gguf";
const rtName = "StreamVox 24k 实时版（源自 Breeze TTS 2）";
const studioName = "StreamVox 24k 原版（源自 Breeze TTS 2）";
const models = [
  { ...ttsModelsFixture[0], model_id: realtime, display_name: rtName, is_default: true, local_state: "downloaded" },
  { ...ttsModelsFixture[0], model_id: original, display_name: studioName, local_state: "downloaded" }
];

function Wizard() {
  const controller = useTtsSetupController("http://localhost", vi.fn());
  return <BootstrapModelStep controller={controller} onContinue={vi.fn()} />;
}

function setup(configured: string | null = null, llama = "metal") {
  const requested: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const response = (data: unknown) => new Response(JSON.stringify(data));
      if (url.endsWith("/models"))
        return response({ provider: "local_streamvox", models, configured_model: configured });
      if (url.endsWith("/configuration"))
        return response({
          confirmed: true,
          selection: { onnx_provider: "cpu", llama_backend: llama },
          model_directory: "/tmp/models",
          capabilities: null
        });
      if (url.endsWith("/status")) return response(createTtsTaskFixture({ model_id: configured }));
      if (url.endsWith("/tasks") && init?.method === "POST") {
        const model = JSON.parse(String(init.body)).model_id;
        requested.push(model);
        return response(createTtsTaskFixture({ task_id: "preview-1", model_id: model, phase: "prepare_voice" }));
      }
      throw new Error("Unexpected request " + url);
    })
  );
  return requested;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Mac 的原版和实时版", () => {
  it("首次配置预选实时版，明确选择原版仍会提交原版", async () => {
    const requested = setup();
    render(<Wizard />);
    const rt = await screen.findByRole("radio", { name: /实时版/ });
    expect((rt as HTMLInputElement).checked).toBe(true);
    expect(screen.getAllByText(/仅限研究与非商业使用/)).toHaveLength(2);
    expect(screen.getByText("默认")).toBeTruthy();
    expect(requested).toEqual([]);
    fireEvent.click(screen.getByRole("radio", { name: /原版/ }));
    fireEvent.click(screen.getByRole("button", { name: "准备并试听" }));
    await waitFor(() => expect(requested).toEqual([original]));
  });

  it("保留已配置的选择", async () => {
    setup(original);
    render(<Wizard />);
    expect(((await screen.findByRole("radio", { name: /原版/ })) as HTMLInputElement).checked).toBe(true);
  });

  it("CPU 配置不会错误启用实时版", async () => {
    setup(null, "cpu");
    render(<Wizard />);
    const input = (await screen.findByRole("radio", { name: /实时版/ })) as HTMLInputElement;
    expect(input.disabled).toBe(true);
    expect(input.checked).toBe(false);
    expect(screen.getByText(/实时版需要 Metal/)).toBeTruthy();
  });

  it.each([
    [original, studioName, realtime, rtName],
    [realtime, rtName, original, studioName]
  ])("设置页可从 %s 切换，准备试听不会伪造确认状态", async (from, oldLabel, to, label) => {
    const requested = setup(from);
    const status = createBootstrapStatusPayload(true);
    status.voice = { ...status.voice, is_ready: true, model_id: from, phase: "ready", role_name: "demo" };
    const onChange = vi.fn();
    render(<TtsSetupPanel baseUrl="http://localhost" status={status} onStatusChange={onChange} />);
    const current = await screen.findByRole("article", { name: oldLabel });
    expect(within(current).getByRole("button", { name: "当前使用" }).hasAttribute("disabled")).toBe(true);
    expect(within(screen.getByRole("article", { name: rtName })).getByText("默认")).toBeTruthy();
    expect(screen.getAllByText(/仅限研究与非商业使用/)).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "准备并试听 " + label }));
    await waitFor(() => expect(requested).toEqual([to]));
    expect(onChange).not.toHaveBeenCalled();
  });

  it("拒绝格式错误的默认标记，角色显示版本名称", () => {
    expect(getStreamVoxModelDisplayName(realtime)).toContain("实时版");
    expect(() =>
      parseTtsModelCatalog({
        provider: "local_streamvox",
        configured_model: null,
        models: [{ ...models[0], is_default: "true" }]
      })
    ).toThrow();
  });
});
