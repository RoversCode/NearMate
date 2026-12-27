import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../../App";
import { SettingsPage } from "./SettingsPage";
import type { LlmConfig, SupportedLlmModelsResponse } from "../../api/contracts/llm";
import {
  createBootstrapStatusPayload,
  createConsoleFetchMock,
  createConsoleSettingsPayload,
  createLlmConfigPayload,
  createSupportedLlmModelsPayload,
  resetConsoleAppTestEnvironment
} from "../../test/consoleAppTestHarness";

vi.mock("../runtime-initialization/RuntimeInitializationGate", () => ({ RuntimeInitializationGate: ({ children }: { children: import("react").ReactNode }) => children }));
afterEach(resetConsoleAppTestEnvironment);

describe("设置分类", () => {
  it("把独立后端基址传给所有设置子面板", async () => {
    const backendBaseUrl = "http://127.0.0.1:8765";
    const fetchMock = createConsoleFetchMock();
    vi.stubGlobal("fetch", fetchMock);

    render(
      <SettingsPage
        audioDeviceApplyResult={null}
        baseUrl={backendBaseUrl}
        bootstrapSaveErrorMessage={null}
        bootstrapStatus={createBootstrapStatusPayload(true)}
        isSaving={false}
        isSavingBootstrap={false}
        llmConfig={createLlmConfigPayload(true) as LlmConfig}
        onLlmConfigSubmit={async () => true}
        onQWeatherSubmit={async () => true}
        onSave={async () => undefined}
        onSettingsSnapshotRefresh={async () => undefined}
        saveErrorMessage={null}
        settings={createConsoleSettingsPayload()}
        shortcutStatus={null}
        supportedLlmModels={createSupportedLlmModelsPayload() as SupportedLlmModelsResponse}
      />
    );

    await waitFor(() => {
      const requestUrls = fetchMock.mock.calls.map(([input]) => input.toString());
      expect(requestUrls).toEqual(expect.arrayContaining([
        `${backendBaseUrl}/api/audio/devices`,
        `${backendBaseUrl}/api/background-agent/config`,
        `${backendBaseUrl}/api/speaker-verification/profile`,
        `${backendBaseUrl}/api/tool-waiting-policies`
      ]));
    });
  });

  it("初次语音配置不启动隐藏的接话模型轮询", async () => {
    const backendBaseUrl = "http://127.0.0.1:8765";
    const fetchMock = createConsoleFetchMock();
    vi.stubGlobal("fetch", fetchMock);

    render(
      <SettingsPage
        audioDeviceApplyResult={null}
        baseUrl={backendBaseUrl}
        bootstrapSaveErrorMessage={null}
        bootstrapStatus={createBootstrapStatusPayload(false)}
        onVoiceSwitchChange={() => {}}
        isSaving={false}
        isSavingBootstrap={false}
        llmConfig={createLlmConfigPayload(true) as LlmConfig}
        onLlmConfigSubmit={async () => true}
        onQWeatherSubmit={async () => true}
        onSave={async () => undefined}
        onSettingsSnapshotRefresh={async () => undefined}
        saveErrorMessage={null}
        settings={createConsoleSettingsPayload()}
        shortcutStatus={null}
        supportedLlmModels={createSupportedLlmModelsPayload() as SupportedLlmModelsResponse}
      />
    );

    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThan(0));
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes("/turn-detection"))).toBe(false);
  });

  it("切换分类保留个人草稿，而且当前分类之外的控件不会进入可访问树", async () => {
    const fetchMock = createConsoleFetchMock();
    vi.stubGlobal("fetch", fetchMock);
    render(<App />);
    const profileTab = await screen.findByRole("tab", { name: "我的信息" });
    expect(screen.queryByRole("button", { name: "保存我的信息" })).toBeNull();
    fireEvent.click(profileTab);
    fireEvent.change(screen.getByLabelText("自我简介"), { target: { value: "保留这份未保存的草稿" } });
    fireEvent.click(screen.getByRole("tab", { name: "声音与语音" }));
    expect(screen.queryByRole("textbox", { name: "自我简介" })).toBeNull();
    fireEvent.click(profileTab);
    expect((screen.getByLabelText("自我简介") as HTMLTextAreaElement).value).toBe("保留这份未保存的草稿");
    expect(fetchMock.mock.calls.some(([, init]) => init?.method === "POST")).toBe(false);
  });

  it("支持方向键和 Home/End 切换分类，并同步焦点与可见面板", async () => {
    vi.stubGlobal("fetch", createConsoleFetchMock());
    render(<App />);
    const general = await screen.findByRole("tab", { name: "常用" });
    fireEvent.keyDown(general, { key: "ArrowRight" });
    expect(document.activeElement).toBe(screen.getByRole("tab", { name: "声音与语音" }));
    expect(screen.getByRole("tabpanel").getAttribute("aria-labelledby")).toBe("settings-tab-voice");
    fireEvent.keyDown(document.activeElement!, { key: "End" });
    await waitFor(() => expect(screen.getByRole("tabpanel").getAttribute("aria-labelledby")).toBe("settings-tab-profile"));
    fireEvent.keyDown(document.activeElement!, { key: "Home" });
    expect(document.activeElement).toBe(general);
  });

  it("支持 CSS 圆点遮罩的浏览器中 AI 与服务三面板彻底消除 input[type=password] 且完整真机配置水合零脏态", async () => {
    vi.stubGlobal("CSS", {
      supports: vi.fn((property: string, value?: string) => property === "-webkit-text-security" && value === "disc")
    });
    const fetchMock = createConsoleFetchMock({
      backgroundAgentConfig: {
        environment: {
          ANTHROPIC_BASE_URL: "https://open.bigmodel.cn/api/anthropic",
          ANTHROPIC_DEFAULT_OPUS_MODEL: "glm-5.3-opus",
          ANTHROPIC_DEFAULT_SONNET_MODEL: "glm-5.3-sonnet",
          ANTHROPIC_DEFAULT_HAIKU_MODEL: "glm-5.3-flash",
          CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
          CLAUDE_CODE_MAX_OUTPUT_TOKENS: "32000",
          ANTHROPIC_CUSTOM_HEADERS: "X-Client:nearmate",
          CLAUDE_CODE_ENABLE_TELEMETRY: "0"
        },
        model: "glm-5.3-flash[1M]",
        effort_level: null,
        max_turns: 0,
        permission_mode: "bypassPermissions",
        credential_type: "auth_token",
        credential_configured: true
      }
    });
    vi.stubGlobal("fetch", fetchMock);
    const onDirtyChange = vi.fn();

    const { container } = render(
      <SettingsPage
        audioDeviceApplyResult={null}
        bootstrapStatus={{
          ...createBootstrapStatusPayload(true),
          has_qweather_api_key: true
        }}
        isSaving={false}
        llmConfig={createLlmConfigPayload(true) as LlmConfig}
        onDirtyChange={onDirtyChange}
        onLlmConfigSubmit={async () => true}
        onQWeatherDelete={async () => true}
        onQWeatherSubmit={async () => true}
        onSave={async () => undefined}
        onSettingsSnapshotRefresh={async () => undefined}
        saveErrorMessage={null}
        settings={createConsoleSettingsPayload()}
        shortcutStatus={null}
        supportedLlmModels={createSupportedLlmModelsPayload() as SupportedLlmModelsResponse}
      />
    );

    fireEvent.click(screen.getByRole("tab", { name: "AI 与服务" }));
    const modelInput = (await screen.findByLabelText("后台工作主模型")) as HTMLInputElement;
    expect(modelInput.value).toBe("glm-5.3-flash[1M]");
    expect((screen.getByLabelText("后台工作最大轮数") as HTMLInputElement).value).toBe("0");
    expect((screen.getByLabelText("后台工作推理强度") as HTMLSelectElement).value).toBe("");
    expect((screen.getByLabelText("后台工作权限模式") as HTMLSelectElement).value).toBe("bypassPermissions");
    expect((screen.getByLabelText("Claude Code 凭据类型") as HTMLSelectElement).value).toBe("auth_token");

    // 整个设置页 DOM 中彻底不再出现原生 password 输入框，阻断 Edge/Chrome 登录表单自动填充启发式。
    expect(container.querySelectorAll('input[type="password"]')).toHaveLength(0);
    const maskedSecretInputs = container.querySelectorAll("input.secret-input-masked");
    expect(maskedSecretInputs).toHaveLength(4);
    for (const secretInput of maskedSecretInputs) {
      expect(secretInput.getAttribute("type")).toBe("text");
      expect(secretInput.getAttribute("data-masked")).toBe("true");
      expect(secretInput.getAttribute("autocomplete")).toBe("off");
    }

    const servicesPanel = container.querySelector("#settings-panel-services")!;
    for (const form of servicesPanel.querySelectorAll("form")) {
      expect(form.getAttribute("autocomplete")).toBe("off");
    }
    for (const label of [
      "ANTHROPIC_BASE_URL",
      "后台工作主模型",
      "DeepSeek 服务地址",
      "Qwen 工作空间 ID（WorkspaceId）",
      "和风天气 API Host"
    ]) {
      const adjacentInput = screen.getByLabelText(label);
      expect(adjacentInput.getAttribute("autocomplete")).toBe("off");
      expect(adjacentInput.getAttribute("data-lpignore")).toBe("true");
      expect(adjacentInput.getAttribute("data-1p-ignore")).toBe("true");
      expect(adjacentInput.getAttribute("data-form-type")).toBe("other");
    }

    // 挂载与异步水合全过程 0 脏点。
    expect(onDirtyChange.mock.calls.some(([dirty]) => dirty === true)).toBe(false);
    for (const tab of screen.getAllByRole("tab")) {
      expect(tab.getAttribute("data-dirty")).toBeNull();
    }
  });
});

it("从设置进入长期记忆面板，不预先获取私人记录",async () => {
  const api=createConsoleFetchMock();
  vi.stubGlobal("fetch",api);
  render(<App />);
  const tab=await screen.findByRole("tab",{name:"长期记忆"});
  expect(api.mock.calls.some(([url])=>String(url).includes("/api/personal-memory"))).toBe(false);
  fireEvent.click(tab);
  await waitFor(()=>expect(api.mock.calls.some(([url])=>String(url).includes("/api/personal-memory"))).toBe(true));
  expect(screen.getByRole("tabpanel").getAttribute("id")).toBe("settings-panel-memory");
});
