// @vitest-environment jsdom

import { act } from "react";
import { fireEvent, within } from "@testing-library/react";
import { createRoot } from "react-dom/client";
import { snapshot } from "../components/adjustmentFixture";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { MaterialContextSnapshot } from "../materials/materialTypes";
import type { ChatMaterialFeedback } from "./chatMaterialFeedback";
import { ChatApp } from "./ChatApp";
import type { ChatRuntime, StagedMaterialMutationResult } from "./useChatRuntime";

const useBootstrapStatusMock = vi.fn();
const useChatRuntimeMock = vi.fn();
const emptyTurnSubmissionState = {
  turnSubmissionsRevision: -1,
  finalizedSubmissionIds: new Set<string>()
};

vi.mock("../bootstrap/useBootstrapStatus", () => ({
  useBootstrapStatus: (...args: unknown[]) => useBootstrapStatusMock(...args)
}));

vi.mock("./useChatRuntime", () => ({
  useChatRuntime: (...args: unknown[]) => useChatRuntimeMock(...args)
}));

describe("ChatApp", () => {
  let container: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  let chatModeRequestListener: ((mode: "collapsed" | "expanded") => void) | null;
  let backgroundInteractionFocusListener: ((requestId: string) => void) | null;
  let removeChatModeRequestListener: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    container = document.createElement("div");
    document.body.appendChild(container);
    root = createRoot(container);
    useBootstrapStatusMock.mockReset();
    useChatRuntimeMock.mockReset();
    // 未准备记忆快照的壳层测试不能向正在运行的本机服务发请求。
    vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 503 })));
    chatModeRequestListener = null;
    backgroundInteractionFocusListener = null;
    removeChatModeRequestListener = vi.fn();
    (window as Window & { companionChat?: unknown }).companionChat = {
      reportDiagnostic: vi.fn(),
      runtime: {
        controlGateway: {
          httpBaseUrl: "http://127.0.0.1:8765",
          websocketUrl: "ws://127.0.0.1:8765/ws/control"
        }
      },
      submitTurn: vi.fn(),
      setChatMode: vi.fn(),
      startChatDrag: vi.fn(),
      moveChatDrag: vi.fn(),
      endChatDrag: vi.fn(),
      getChatMode: vi.fn(async () => null),
      onChatModeRequested: vi.fn((listener: (mode: "collapsed" | "expanded") => void) => {
        chatModeRequestListener = listener;
        return removeChatModeRequestListener;
      }),
      onFocusBackgroundAgentInteraction: vi.fn((listener: (requestId: string) => void) => {
        backgroundInteractionFocusListener = listener;
        return () => {
          backgroundInteractionFocusListener = null;
        };
      }),
      captureClipboardImageMaterial: vi.fn(async () => null)
    };
  });

  afterEach(() => {
    act(() => {
      root.unmount();
    });
    container.remove();
    vi.unstubAllGlobals();
    delete (window as Window & { companionChat?: unknown }).companionChat;
  });

  it("默认同时显示对话和右侧的语音、任务、提醒、余额、技能，只有手动切换才隐藏状态栏", () => {
    renderReadyChat();
    const view = within(container);
    const rail = view.getByRole("complementary", { name: "当前状态" });
    const toggle = view.getByRole("button", { name: "陪伴状态栏" });
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(view.getAllByText("等待唤醒")).toHaveLength(1);
    for (const label of ["等待唤醒", "陪伴状态", "进行中的任务", "提醒", "模型账户余额", "已启用技能"]) {
      expect(within(rail).getByText(label)).toBeTruthy();
    }
    const editor = view.getByRole<HTMLTextAreaElement>("textbox", { name: "输入消息" });
    fireEvent.input(editor, { target: { value: "记一下" } });
    fireEvent.keyDown(editor, { key: "Escape" });
    expect(rail.hidden).toBe(false);
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(view.queryByRole("complementary")).toBeNull();
    expect(view.getByText("等待唤醒")).toBeTruthy();
    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");
    expect(rail.hidden).toBe(false);
    expect(editor.value).toBe("记一下");
  });

  it("切换语音状态时即时更新右栏，收起聊天再展开后状态仍与消息并排", () => {
    renderReadyChat();
    const view = within(container);
    renderReadyChat({
      voiceState: "listening", liveTranscript: "我在试一下语音",
      companionStatus: { state: "listening", label: "正在听", description: "继续就好。",
        wakeMode: "followup", wakeLabel: "无需再唤醒", manualToggleRevision: null }
    });
    const rail = within(view.getByRole("complementary", { name: "当前状态" }));
    expect(rail.getByText("正在听")).toBeTruthy();
    expect(rail.getByText("无需再唤醒")).toBeTruthy();
    expect(view.getByText("我在试一下语音")).toBeTruthy();
    act(() => chatModeRequestListener?.("collapsed"));
    act(() => chatModeRequestListener?.("expanded"));
    expect(view.getByRole("complementary").textContent).toContain("正在听");
  });

  it("麦克风断开后不再提示语音唤醒，保留文字输入，重连后自动恢复正确状态", async () => {
    const openConsole = vi.fn();
    const unsubscribe = vi.fn();
    let notify!: (ready: boolean) => void;
    let snapshot!: (ready: boolean) => void;
    const initial = new Promise<boolean>(resolve => { snapshot = resolve; });
    Object.assign(window.companionChat!, {
      openConsole,
      getMicrophoneAvailable: () => initial,
      onMicrophoneAvailability: (listener: typeof notify) => { notify = listener; return unsubscribe; }
    });
    const { submitText } = renderReadyChat();
    const view = within(container);
    act(() => notify(false));
    await act(async () => snapshot(true));
    expect(view.queryByText("等待唤醒")).toBeNull();
    expect(container.textContent).not.toContain("叫我一声");
    expect(view.getByText("麦克风未连接")).toBeTruthy();
    fireEvent.click(view.getByRole("button", { name: "检查语音设置" }));
    expect(openConsole).toHaveBeenCalledWith({ section: "settings" });
    fireEvent.click(view.getByRole("button", { name: "陪伴状态栏" }));
    expect(view.getByText("麦克风未连接")).toBeTruthy();
    const editor = view.getByRole("textbox", { name: "输入消息" });
    fireEvent.input(editor, { target: { value: "还能发文字" } });
    await act(async () => { fireEvent.keyDown(editor, { key: "Enter" }); });
    expect(submitText).toHaveBeenCalledWith("还能发文字");
    act(() => notify(true));
    expect(view.queryByText("麦克风未连接")).toBeNull();
    expect(view.getByText("等待唤醒")).toBeTruthy();
    act(() => root.render(null));
    expect(unsubscribe).toHaveBeenCalled();
  });

  it("开场选项只写入可修改的草稿，已有输入时收起，不自动发送", () => {
    const { submitText } = renderReadyChat();
    const view = within(container);
    const editor = view.getByRole<HTMLTextAreaElement>("textbox", { name: "输入消息" });
    fireEvent.click(view.getByRole("button", { name: "设个提醒" }));
    expect(editor.value).toContain("提醒我");
    expect(document.activeElement).toBe(editor);
    expect(editor.selectionStart).toBe(editor.value.length);
    expect(submitText).not.toHaveBeenCalled();
    fireEvent.input(editor, { target: { value: "我在打字" } });
    expect(view.queryByRole("button", { name: "设个提醒" })).toBeNull();
    fireEvent.input(editor, { target: { value: "" } });
    expect(view.getByRole("button", { name: "设个提醒" })).toBeTruthy();
    renderReadyChat({ voiceState: "listening", liveTranscript: "先听我说" });
    expect(view.queryByRole("button", { name: "设个提醒" })).toBeNull();
    expect(view.getByText("先听我说")).toBeTruthy();
  });

  it("详情收起时也能查收整批响铃和后台重启提示", () => {
    const { workspace } = renderReadyChat();
    const ringing = ["喝水", "项目会"].map((content, index) => ({
      ...snapshot.active[0], reminder_id: String(index), content, state: "ringing" as const,
      can_dismiss: true, can_modify: false, can_cancel: false
    }));
    const updated = {
      ...workspace, runtimeRestartMessage: "后台已重启",
      reminderSnapshot: { ...snapshot, active: ringing, adjustment: undefined }
    };
    renderReadyChat({ workspace: updated });
    const view = within(container);
    fireEvent.click(view.getByRole("button", { name: "陪伴状态栏" }));
    expect(view.queryByRole("complementary")).toBeNull();
    expect(view.getByRole("region", { name: "提醒响铃" }).textContent).toContain("喝水");
    expect(view.getByRole("region", { name: "提醒响铃" }).textContent).toContain("项目会");
    expect(view.getByText("后台已重启")).toBeTruthy();
    fireEvent.click(view.getByRole("button", { name: "知道了" }));
    expect(workspace.requestDismissReminders).toHaveBeenCalledWith(snapshot.runtime_id, ["0", "1"]);
    fireEvent.click(view.getByRole("button", { name: "陪伴状态栏" }));
    expect(view.getAllByRole("button", { name: "知道了" })).toHaveLength(1);
  });

  it("⌘F 从最新消息查找，输入法选词不跳转，Escape 优先退出查找并恢复原草稿焦点", () => {
    const messages = ["会在湖边开吗？", "晚上去湖边。", "另一个地方"].map((text, index) => ({
      id: String(index), role: "assistant" as const, senderName: "火花", createdAt: Date.now(), text
    }));
    const { submitText } = renderReadyChat({
      state: { ...emptyTurnSubmissionState, companionName: "火花", messages, draftAssistantText: "还在生成的湖边" }
    });
    const view = within(container);
    const editor = view.getByRole<HTMLTextAreaElement>("textbox", { name: "输入消息" });
    act(() => editor.focus());
    fireEvent.input(editor, { target: { value: "明天呢" } });
    fireEvent.keyDown(editor, { key: "f", metaKey: true });
    const find = view.getByRole("searchbox", { name: "查找本次对话" });
    expect(document.activeElement).toBe(find);
    fireEvent.change(find, { target: { value: "湖边" } });
    const active = () => container.querySelector('article[aria-current="true"]');
    expect(active()?.textContent).toContain("晚上去");
    expect(active()?.querySelector("mark")?.textContent).toBe("湖边");
    expect(container.querySelectorAll("mark")).toHaveLength(2);
    fireEvent.keyDown(find, { key: "Enter", isComposing: true });
    expect(active()?.textContent).toContain("晚上去");
    fireEvent.keyDown(find, { key: "Enter" });
    expect(active()?.textContent).toContain("会在");
    fireEvent.keyDown(find, { key: "Enter", shiftKey: true });
    expect(active()?.textContent).toContain("晚上去");
    fireEvent.change(find, { target: { value: "找不到的词" } });
    expect(view.getByText("无结果")).toBeTruthy();
    expect(active()).toBeNull();
    fireEvent.keyDown(find, { key: "Escape" });
    expect(view.queryByRole("searchbox")).toBeNull();
    expect(document.activeElement).toBe(editor);
    expect(editor.value).toBe("明天呢");
    expect(submitText).not.toHaveBeenCalled();
    expect(view.getByRole("complementary")).toBeTruthy();
  });

  it("查找按字面匹配，能在新消息到达时留在选中的消息，长链接仍使用完整原地址", () => {
    const url = "https://example.org/" + "a".repeat(80) + "?q=Cat+";
    const openExternalUrl = vi.fn(async () => undefined);
    window.companionChat!.openExternalUrl = openExternalUrl;
    const state = {
      ...emptyTurnSubmissionState, companionName: "火花", draftAssistantText: "",
      messages: [url, "Cat+狗"].map((text, i) => ({
        id: String(i), role: "assistant" as const, senderName: "火花", createdAt: Date.now(), text
      }))
    };
    renderReadyChat({ state });
    const view = within(container);
    fireEvent.click(view.getByRole("button", { name: "查找消息" }));
    const find = view.getByRole("searchbox");
    fireEvent.change(find, { target: { value: "CAT+" } });
    fireEvent.click(view.getByRole("button", { name: "上一条匹配" }));
    expect(view.getByRole("link").closest("article")?.getAttribute("aria-current")).toBe("true");
    renderReadyChat({ state: { ...state, messages: [...state.messages, { ...state.messages[1], id: "new" }] } });
    expect(view.getByRole("link").closest("article")?.getAttribute("aria-current")).toBe("true");
    fireEvent.click(view.getByRole("link"));
    expect(openExternalUrl).toHaveBeenCalledWith(url);
    fireEvent.change(find, { target: { value: "[.*" } });
    expect(view.getByText("无结果")).toBeTruthy();
    fireEvent.click(view.getByRole("button", { name: "关闭查找" }));
    expect(container.querySelector("mark")).toBeNull();
  });

  it("collapsed 是隐藏态，不渲染独立聊天球", async () => {
    const getChatMode = vi.fn(async () => "collapsed" as const);
    (window as Window & { companionChat?: { getChatMode?: typeof getChatMode } }).companionChat!.getChatMode = getChatMode;
    renderReadyChat({}, { expand: false });
    await act(async () => { await Promise.resolve(); });
    expect(container.querySelector(".chat-dock-orb")).toBeNull();
    expect(container.querySelector(".chat-shell")).toBeNull();
  });

  it("初始窗口状态迟到时，不覆盖用户已经发出的收起命令", async () => {
    let hydrate!: (value: "expanded") => void;
    const initial = new Promise<"expanded">(resolve => { hydrate = resolve; });
    window.companionChat!.getChatMode = () => initial;
    renderReadyChat({}, { expand: false });
    fireEvent.click(within(container).getByRole("button", { name: "收起聊天窗口" }));
    await act(async () => hydrate("expanded"));
    expect(container.querySelector(".chat-shell")).toBeNull();
  });

  it("初始窗口状态迟到时，不覆盖主进程刚发出的展开命令", async () => {
    let hydrate!: (value: "collapsed") => void;
    const initial = new Promise<"collapsed">(resolve => { hydrate = resolve; });
    window.companionChat!.getChatMode = () => initial;
    renderReadyChat({}, { expand: false });
    act(() => chatModeRequestListener?.("expanded"));
    await act(async () => hydrate("collapsed"));
    expect(within(container).getByRole("complementary", { name: "当前状态" })).toBeTruthy();
  });

  it("展开态点击收起按钮会隐藏 Chat", () => {
    const chatBridge = (window as Window & { companionChat?: { setChatMode?: ReturnType<typeof vi.fn> } }).companionChat!;
    renderReadyChat();

    act(() => {
      (container.querySelector('button[aria-label="收起聊天窗口"]') as HTMLButtonElement).click();
    });

    expect(container.querySelector(".chat-dock-orb")).toBeNull();
    expect(container.querySelector(".chat-shell")).toBeFalsy();
    expect(chatBridge.setChatMode).toHaveBeenLastCalledWith("collapsed");
  });

  it("加载态展示连接中提示，未初始化态透传打开控制台与收起入口", () => {
    const openConsole = vi.fn();
    const setChatMode = vi.fn();
    const chatBridge = (window as Window & {
      companionChat?: { openConsole?: typeof openConsole; setChatMode?: typeof setChatMode };
    }).companionChat!;
    chatBridge.openConsole = openConsole;
    chatBridge.setChatMode = setChatMode;

    useBootstrapStatusMock.mockReturnValue({
      status: "loading",
      reason: null,
      retry: vi.fn()
    });
    act(() => {
      root.render(<ChatApp />);
    });
    expect(container.textContent).toContain("连接中");
    expect(container.textContent).not.toContain("暂不可用");

    useBootstrapStatusMock.mockReturnValue({
      status: "blocked",
      reason: "uninitialized",
      retry: vi.fn()
    });
    act(() => {
      root.render(<ChatApp />);
    });
    const openButton = Array.from(container.querySelectorAll("button"))
      .find(button => button.textContent === "打开控制台") as HTMLButtonElement;
    const closeButton = container.querySelector('button[aria-label="收起聊天窗口"]') as HTMLButtonElement;
    act(() => {
      openButton.click();
      closeButton.click();
    });
    expect(openConsole).toHaveBeenCalledWith({ section: "settings" });
    expect(setChatMode).toHaveBeenCalledWith("collapsed");
  });

  it("展开态只提供单一收起按钮，并在收起再展开后保留输入草稿", () => {
    const chatBridge = (window as Window & { companionChat?: { setChatMode?: ReturnType<typeof vi.fn> } }).companionChat!;
    renderReadyChat();
    expect(container.querySelector('button[aria-label="关闭聊天窗口"]')).toBeNull();

    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;
    act(() => {
      textarea.value = "尚未发出的草稿";
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
    });

    act(() => {
      (container.querySelector('button[aria-label="收起聊天窗口"]') as HTMLButtonElement).click();
    });

    expect(container.querySelector(".chat-dock-orb")).toBeNull();
    expect(container.querySelector(".chat-shell")).toBeFalsy();
    expect(chatBridge.setChatMode).toHaveBeenLastCalledWith("collapsed");

    act(() => {
      chatModeRequestListener?.("expanded");
    });
    expect((container.querySelector("textarea") as HTMLTextAreaElement).value).toBe("尚未发出的草稿");
  });

  it("主进程请求 collapsed 时，展开态聊天窗会回到隐藏态且不聚焦输入框", () => {
    renderReadyChat();
    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;
    const focusSpy = vi.spyOn(textarea, "focus");

    act(() => {
      chatModeRequestListener?.("collapsed");
    });

    expect(container.querySelector(".chat-dock-orb")).toBeNull();
    expect(container.querySelector(".chat-shell")).toBeFalsy();
    expect(focusSpy).not.toHaveBeenCalled();
  });

  it("桌宠气泡点击事件会展开聊天并在消息容器内定位对应待答卡片", async () => {
    const requestId = "123e4567-e89b-42d3-a456-426614174000";
    renderReadyChat({
      state: {
        ...emptyTurnSubmissionState,
        messages: [{
          id: `agent-interaction-${requestId}`,
          role: "assistant",
          senderName: "火花",
          text: "",
          createdAt: 1710000000000,
          kind: "agent_interaction",
          agentInteraction: {
            requestId,
            activityId: "123e4567-e89b-42d3-a456-426614174001",
            kind: "permission",
            toolName: "Bash",
            inputData: { command: "ffmpeg -i input.wav output.mp3" },
            questions: [],
            actionSummary: "运行完成当前任务所需的命令",
            grantScope: "activity",
            status: "pending"
          }
        }],
        draftAssistantText: "",
        companionName: "火花"
      }
    }, { expand: false });

    await act(async () => {
      backgroundInteractionFocusListener?.(requestId);
    });

    const interactionCard = container.querySelector<HTMLElement>(
      `[data-background-interaction-id="${requestId}"]`
    );
    expect(container.querySelector(".chat-shell")).toBeTruthy();
    expect(interactionCard).toBeTruthy();
    expect(interactionCard?.dataset.highlighted).toBe("true");
    expect(document.activeElement).toBe(interactionCard);
  });

  it("用户正在输入框打字时，权限卡定位只高亮滚动绝不抢占输入焦点", () => {
    const requestId = "123e4567-e89b-42d3-a456-426614174099";
    renderReadyChat({
      state: {
        ...emptyTurnSubmissionState,
        messages: [{
          id: `agent-interaction-${requestId}`,
          role: "assistant",
          senderName: "火花",
          text: "",
          createdAt: 1710000000000,
          kind: "agent_interaction",
          agentInteraction: {
            requestId,
            activityId: "123e4567-e89b-42d3-a456-426614174001",
            kind: "permission",
            toolName: "Bash",
            inputData: {},
            questions: [],
            actionSummary: "运行脚本",
            grantScope: "activity",
            status: "pending"
          }
        }],
        draftAssistantText: "",
        companionName: "火花"
      }
    });

    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;
    act(() => {
      textarea.focus();
    });
    expect(document.activeElement).toBe(textarea);

    act(() => {
      backgroundInteractionFocusListener?.(requestId);
    });

    const interactionCard = container.querySelector<HTMLElement>(
      `[data-background-interaction-id="${requestId}"]`
    );
    expect(interactionCard?.dataset.highlighted).toBe("true");
    expect(document.activeElement).toBe(textarea);
  });

  it("隐藏态不创建聊天拖拽入口", async () => {
    type DragBridge = {
      startChatDrag: ReturnType<typeof vi.fn>;
      moveChatDrag: ReturnType<typeof vi.fn>;
      endChatDrag: ReturnType<typeof vi.fn>;
    };
    const chatBridge = (window as Window & { companionChat?: DragBridge }).companionChat!;
    renderReadyChat({}, { expand: false });
    await act(async () => { await Promise.resolve(); });
    expect(container.querySelector(".chat-dock-orb")).toBeNull();
    expect(chatBridge.startChatDrag).not.toHaveBeenCalled();
  });

  it("按左右两侧展示用户和虚拟伴侣气泡，并使用各自头像", () => {
    renderReadyChat({
      state: {
        ...emptyTurnSubmissionState,
        messages: [
          {
            id: "user-1",
            role: "user",
            senderName: "master",
            text: "你好",
            createdAt: 1710000000000
          },
          {
            id: "assistant-1",
            role: "assistant",
            senderName: "火花",
            text: "我在。",
            createdAt: 1710000001000
          }
        ],
        draftAssistantText: "",
        companionName: "火花"
      }
    });

    const userMessage = container.querySelector('[data-role="user"]');
    const assistantMessage = container.querySelector('[data-role="assistant"]');

    expect(userMessage?.textContent).toContain("master");
    expect(userMessage?.textContent).toContain("你好");
    expect(userMessage?.querySelector("img")?.getAttribute("src")).toContain("user_icon");
    expect(userMessage?.querySelector("img")?.parentElement).toBe(
      userMessage?.querySelector(".chat-message-content")?.parentElement
    );
    expect(assistantMessage?.textContent).toContain("火花");
    expect(assistantMessage?.textContent).toContain("我在。");
    expect(assistantMessage?.querySelector("img")?.getAttribute("src")).toContain("icon");
  });

  it("消息变化时只滚动聊天记录容器，不依赖页面锚点滚动", () => {
    renderReadyChat({
      state: {
        ...emptyTurnSubmissionState,
        messages: [
          {
            id: "user-1",
            role: "user",
            senderName: "master",
            text: "第一条",
            createdAt: 1710000000000
          },
          {
            id: "assistant-1",
            role: "assistant",
            senderName: "火花",
            text: "第二条",
            createdAt: 1710000001000
          }
        ],
        draftAssistantText: "",
        companionName: "火花"
      }
    });

    const messageList = container.querySelector(".chat-message-list") as HTMLElement;

    Object.defineProperty(messageList, "scrollHeight", {
      configurable: true,
      value: 1234
    });

    renderReadyChat({
      state: {
        ...emptyTurnSubmissionState,
        messages: [
          {
            id: "user-1",
            role: "user",
            senderName: "master",
            text: "第一条",
            createdAt: 1710000000000
          },
          {
            id: "assistant-1",
            role: "assistant",
            senderName: "火花",
            text: "第二条",
            createdAt: 1710000001000
          },
          {
            id: "user-2",
            role: "user",
            senderName: "master",
            text: "第三条",
            createdAt: 1710000002000
          }
        ],
        draftAssistantText: "",
        companionName: "火花"
      }
    });

    expect(messageList.scrollTop).toBe(1234);
  });

  it("输入文本发送时会修剪首尾空白并调用 runtime.submitText", async () => {
    const submitText = vi.fn(async () => undefined);
    renderReadyChat({ submitText });

    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;
    const sendButton = Array.from(container.querySelectorAll("button")).find(
      button => button.textContent === "发送"
    ) as HTMLButtonElement;

    act(() => {
      textarea.value = "  明天天气怎么样  ";
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
    });

    await act(async () => {
      sendButton.click();
      await Promise.resolve();
    });

    expect(submitText).toHaveBeenCalledWith("明天天气怎么样");
  });

  it("输入框按 Enter 会直接发送，Shift+Enter 仍保留给换行", async () => {
    const submitText = vi.fn(async () => undefined);
    renderReadyChat({ submitText });

    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;

    act(() => {
      textarea.value = "第一行";
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      textarea.dispatchEvent(new KeyboardEvent("keydown", {
        key: "Enter",
        bubbles: true,
        shiftKey: true
      }));
    });
    expect(submitText).not.toHaveBeenCalled();

    const enterEvent = new KeyboardEvent("keydown", {
      key: "Enter",
      bubbles: true,
      cancelable: true
    });

    await act(async () => {
      textarea.dispatchEvent(enterEvent);
      await Promise.resolve();
    });

    expect(enterEvent.defaultPrevented).toBe(true);
    expect(submitText).toHaveBeenCalledWith("第一行");
  });

  it("提交错误时展示错误文案且保留草稿", async () => {
    renderReadyChat({
      submitText: vi.fn(async () => { throw new Error("network"); }),
      textSubmitError: "文本发送失败，请稍后重试。"
    });

    expect(container.textContent).toContain("文本发送失败，请稍后重试。");
  });

  it("本轮 staged 材料有内容时展示本轮材料栏", () => {
    renderReadyChat({
      materialContext: {
        revision: 1,
        turn_material_context: {
          staged_materials: [
            makeMaterialItem({ material_id: "material-2", display_name: "a.md" }),
            makeMaterialItem({ material_id: "material-3", display_name: "b.md" })
          ],
          active: {
            context_id: "turn-context-1",
            turn_id: "turn-1",
            created_at: "2026-07-06T10:00:00+08:00",
            attachments: [makeMaterialItem({ material_id: "material-active", display_name: "本轮材料.md" })]
          }
        },
        recent_materials: []
      }
    });

    expect(container.textContent).toContain("本轮材料");
    expect(container.textContent).toContain("2 项");
    expect(container.textContent).toContain("a.md");
    expect(container.textContent).toContain("b.md");
    expect(container.textContent).not.toContain("当前环境快照");
    expect(container.textContent).not.toContain("本轮材料.md");
    expect(container.querySelector(".material-shelf-strip")).toBeTruthy();
  });

  it("点击材料缩略图删除按钮时调用 runtime.removeMaterialItem", async () => {
    const removeMaterialItem = vi.fn<(_: string) => Promise<void>>().mockResolvedValue(undefined);
    renderReadyChat({
      removeMaterialItem,
      materialContext: {
        revision: 1,
        turn_material_context: {
          staged_materials: [makeMaterialItem({ material_id: "material-2", display_name: "a.md" })],
          active: null
        },
        recent_materials: []
      }
    });

    const deleteButton = container.querySelector('button[aria-label="删除 a.md"]') as HTMLButtonElement;
    await act(async () => {
      deleteButton.click();
      await Promise.resolve();
    });

    expect(removeMaterialItem).toHaveBeenCalledWith("material-2");
  });

  it("近期材料默认紧凑折叠，展开自动刷新并支持二次确认忘记", async () => {
    const refreshMaterialContext = vi.fn(async () => undefined);
    const forgetRecentMaterial = vi.fn(async () => undefined);
    renderReadyChat({
      refreshMaterialContext,
      forgetRecentMaterial,
      materialContext: {
        revision: 2,
        turn_material_context: { staged_materials: [], active: null },
        recent_materials: [{
          display_name: "project",
          path: "G:\\workspace\\project",
          material_kind: "dragged_folder",
          node_kind: "directory",
          media_class: "mixed_or_document",
          status: "available"
        }]
      }
    });

    expect(container.textContent).toContain("NearMate 当前记得");
    expect(container.textContent).not.toContain("目录 · 可用");
    expect(container.querySelector(".material-shelf")).toBeNull();

    await act(async () => {
      (container.querySelector(".recent-material-shelf-toggle") as HTMLButtonElement).click();
      await Promise.resolve();
    });

    expect(refreshMaterialContext).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain("project");
    expect(container.textContent).toContain("目录 · 可用");

    await act(async () => {
      (Array.from(container.querySelectorAll("button"))
        .find(button => button.textContent === "刷新") as HTMLButtonElement).click();
      (container.querySelector('button[aria-label="忘记 project"]') as HTMLButtonElement).click();
      await Promise.resolve();
    });
    expect(forgetRecentMaterial).not.toHaveBeenCalled();

    await act(async () => {
      (container.querySelector('button[aria-label="确认忘记 project"]') as HTMLButtonElement).click();
      await Promise.resolve();
    });

    expect(refreshMaterialContext).toHaveBeenCalledTimes(2);
    expect(forgetRecentMaterial).toHaveBeenCalledWith("G:\\workspace\\project");
  });

  it("拖拽文件进入聊天窗口时只追加 staged 材料，不提交文本 turn", async () => {
    const submitText = vi.fn(async () => undefined);
    const addStagedMaterials = vi.fn<(_: unknown[]) => Promise<StagedMaterialMutationResult>>()
      .mockResolvedValue(makeStagedMutationResult({
        feedback: { kind: "warning", text: "已添加 1 项，1 项格式不支持，已过滤" }
      }));
    (window as Window & { companionChat?: { getPathForFile?(file: File): string } }).companionChat!.getPathForFile = vi.fn(
      () => "G:\\docs\\report.md"
    );
    renderReadyChat({ submitText, addStagedMaterials });
    const chatHistory = container.querySelector(".chat-history-surface") as HTMLElement;
    const file = new File(["hello"], "report.md", { type: "text/markdown" });
    const dropEvent = new Event("drop", { bubbles: true, cancelable: true }) as DragEvent;
    Object.defineProperty(dropEvent, "dataTransfer", {
      value: {
        files: [file]
      }
    });

    await act(async () => {
      chatHistory.dispatchEvent(dropEvent);
      await Promise.resolve();
    });

    expect(addStagedMaterials).toHaveBeenCalledTimes(1);
    expect(addStagedMaterials).toHaveBeenCalledWith([
      {
        kind: "dragged_file",
        source: "drag_drop",
        display_name: "report.md",
        path: "G:\\docs\\report.md"
      }
    ]);
    expect(submitText).not.toHaveBeenCalled();
    expect(container.textContent).toContain("已添加 1 项，1 项格式不支持，已过滤");
  });

  it("粘贴图片时会追加 staged 材料且不提交文本 turn", async () => {
    const submitText = vi.fn(async () => undefined);
    const managedAssetId = "asset-clipboard-image";
    const addStagedMaterials = vi.fn<(_: unknown[]) => Promise<StagedMaterialMutationResult>>()
      .mockResolvedValue(makeStagedMutationResult({
        stagedMaterials: [makeMaterialItem({
          kind: "clipboard_image",
          managed_asset_id: managedAssetId
        })]
      }));
    const chatBridge = (window as Window & {
      companionChat?: {
        captureClipboardImageMaterial?(): Promise<unknown>;
        getMaterialThumbnail?(path: string): Promise<string | null>;
      };
    }).companionChat!;
    chatBridge.captureClipboardImageMaterial = vi.fn(
      async () => ({
        kind: "clipboard_image",
        source: "clipboard",
        display_name: "剪贴板图片",
        path: "G:\\Temp\\clipboard.png",
        managed_asset_id: managedAssetId
      })
    );
    chatBridge.getMaterialThumbnail = vi.fn(async () => "data:image/png;base64,preview");
    renderReadyChat({ submitText, addStagedMaterials });
    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;

    await act(async () => {
      textarea.dispatchEvent(new Event("paste", { bubbles: true, cancelable: true }));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(addStagedMaterials).toHaveBeenCalledWith([
      {
        kind: "clipboard_image",
        source: "clipboard",
        display_name: "剪贴板图片",
        path: "G:\\Temp\\clipboard.png",
        managed_asset_id: managedAssetId
      }
    ]);
    expect(chatBridge.getMaterialThumbnail).not.toHaveBeenCalled();
    expect(submitText).not.toHaveBeenCalled();
  });

  it("粘贴图片追加本轮待提交材料失败时展示错误", async () => {
    const chatBridge = (window as Window & {
      companionChat?: {
        captureClipboardImageMaterial?(): Promise<unknown>;
        getMaterialThumbnail?(path: string): Promise<string | null>;
      };
    }).companionChat!;
    chatBridge.captureClipboardImageMaterial = vi.fn(async () => ({
      kind: "clipboard_image",
      source: "clipboard",
      display_name: "剪贴板图片",
      path: "G:\\Temp\\clipboard.png",
      managed_asset_id: "asset-clipboard-image"
    }));
    chatBridge.getMaterialThumbnail = vi.fn(async () => null);
    renderReadyChat({
      addStagedMaterials: vi.fn<(_: unknown[]) => Promise<StagedMaterialMutationResult>>()
        .mockRejectedValue(new Error("append failed"))
    });
    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;

    await act(async () => {
      textarea.dispatchEvent(new Event("paste", { bubbles: true, cancelable: true }));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("材料添加失败，请稍后重试。");
  });

  it("粘贴图片未出现在 Backend 权威快照时按事务失败处理", async () => {
    const chatBridge = (window as Window & {
      companionChat?: { captureClipboardImageMaterial?(): Promise<unknown> };
    }).companionChat!;
    chatBridge.captureClipboardImageMaterial = vi.fn(async () => ({
      kind: "clipboard_image",
      source: "clipboard",
      display_name: "剪贴板图片",
      path: "G:\\Temp\\clipboard.png",
      managed_asset_id: "asset-not-retained"
    }));
    renderReadyChat({
      addStagedMaterials: vi.fn<(_: unknown[]) => Promise<StagedMaterialMutationResult>>()
        .mockResolvedValue(makeStagedMutationResult())
    });
    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;

    await act(async () => {
      textarea.dispatchEvent(new Event("paste", { bubbles: true, cancelable: true }));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("粘贴处理失败，请重试。");
    expect(textarea.readOnly).toBe(false);
  });

  it("拖拽文件无法解析路径时展示错误且不提交材料", async () => {
    const submitText = vi.fn(async () => undefined);
    (window as Window & { companionChat?: { getPathForFile?(file: File): string } }).companionChat!.getPathForFile = vi.fn(
      () => ""
    );
    renderReadyChat({ submitText });
    const chatShell = container.querySelector(".chat-shell") as HTMLElement;
    const file = new File(["hello"], "report.md", { type: "text/markdown" });
    const dropEvent = new Event("drop", { bubbles: true, cancelable: true }) as DragEvent;
    Object.defineProperty(dropEvent, "dataTransfer", {
      value: {
        files: [file]
      }
    });

    await act(async () => {
      chatShell.dispatchEvent(dropEvent);
      await Promise.resolve();
    });

    expect(submitText).not.toHaveBeenCalled();
    expect(container.textContent).toContain("没有拿到文件路径");
  });

  it("拖拽进入聊天窗口后即使释放到窗口外，也会收起投递遮罩", () => {
    renderReadyChat();
    const chatShell = container.querySelector(".chat-shell") as HTMLElement;

    act(() => {
      chatShell.dispatchEvent(new Event("dragover", { bubbles: true, cancelable: true }));
    });

    expect(container.textContent).toContain("松开以添加到本轮材料");

    act(() => {
      window.dispatchEvent(new Event("dragend"));
    });

    expect(container.textContent).not.toContain("松开以添加到本轮材料");
  });

  it("剪贴板无图片时不误报粘贴失败", async () => {
    renderReadyChat();
    const textarea = container.querySelector("textarea") as HTMLTextAreaElement;

    await act(async () => {
      textarea.dispatchEvent(new Event("paste", { bubbles: true, cancelable: true }));
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.querySelector('[role="alert"]')).toBeNull();
  });

  it("材料失败报告支持手动关闭并调用 clearMaterialFailureReport", async () => {
    const clearMaterialFailureReport = vi.fn(async () => undefined);
    const chatBridge = (window as Window & {
      companionChat?: {
        getMaterialFailureReport?(): Promise<unknown>;
        clearMaterialFailureReport?: typeof clearMaterialFailureReport;
      };
    }).companionChat!;
    chatBridge.getMaterialFailureReport = vi.fn(async () => ({
      revision: 2,
      report: {
        phase: "admission",
        items: [{
          displayName: "bad.exe",
          category: "unsupported",
          reason: "unsupported_extension"
        }]
      }
    }));
    chatBridge.clearMaterialFailureReport = clearMaterialFailureReport;

    renderReadyChat();
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(container.textContent).toContain("bad.exe");
    act(() => {
      (container.querySelector('button[aria-label="关闭材料失败提示"]') as HTMLButtonElement).click();
    });

    expect(container.textContent).not.toContain("bad.exe");
    expect(clearMaterialFailureReport).toHaveBeenCalledOnce();
  });

  it("长文本自动转材料后展示专属说明，且不被主进程随后的重复广播覆盖", async () => {
    let feedbackListener: ((payload: unknown) => void) | null = null;
    const managedAssetId = "asset-long-paste";
    const originalFetch = globalThis.fetch;
    globalThis.fetch = vi.fn(async () => ({
      ok: true,
      json: async () => ({ disposition: "material" })
    })) as unknown as typeof fetch;

    try {
      const chatBridge = (window as Window & {
        companionChat?: {
          createComposerTextMaterial?(text: string): Promise<unknown>;
          onMaterialDeliveryFeedback?(listener: (payload: unknown) => void): () => void;
        };
      }).companionChat!;
      chatBridge.createComposerTextMaterial = vi.fn(async () => ({
        kind: "clipboard_text",
        source: "composer_paste",
        display_name: "粘贴文本.txt",
        path: "G:\\Temp\\pasted.txt",
        managed_asset_id: managedAssetId
      }));
      chatBridge.onMaterialDeliveryFeedback = vi.fn((listener: (payload: unknown) => void) => {
        feedbackListener = listener;
        return vi.fn();
      });

      const addStagedMaterials = vi.fn<(_: unknown[]) => Promise<StagedMaterialMutationResult>>()
        .mockResolvedValue(makeStagedMutationResult({
          feedback: { kind: "success", text: "已添加 1 项" },
          stagedMaterials: [makeMaterialItem({
            kind: "clipboard_text",
            display_name: "粘贴文本.txt",
            managed_asset_id: managedAssetId
          })]
        }));

      renderReadyChat({ addStagedMaterials });
      const textarea = container.querySelector("textarea") as HTMLTextAreaElement;
      const pasteEvent = new Event("paste", { bubbles: true, cancelable: true }) as ClipboardEvent;
      Object.defineProperty(pasteEvent, "clipboardData", {
        value: { getData: () => "超长粘贴文本内容", files: [] }
      });

      await act(async () => {
        textarea.dispatchEvent(pasteEvent);
        await Promise.resolve();
        await Promise.resolve();
        await Promise.resolve();
      });

      expect(container.textContent).toContain("粘贴文本较长，已自动转为本轮材料「粘贴文本.txt」");

      // 模拟主进程在 invoke 返回之后补到一条完全相同的通用广播，不能覆盖专属提示。
      act(() => {
        feedbackListener?.({ kind: "success", text: "已添加 1 项" });
      });
      expect(container.textContent).toContain("粘贴文本较长，已自动转为本轮材料「粘贴文本.txt」");
      expect(container.textContent).not.toContain("已添加 1 项");

      // 后续新操作（例如从虚拟形象拖入文件）先发 progress 再发 success，正常展示。
      act(() => {
        feedbackListener?.({ kind: "progress", text: "正在检查 1 项…" });
        feedbackListener?.({ kind: "success", text: "已添加 1 项" });
      });
      expect(container.textContent).toContain("已添加 1 项");
    } finally {
      globalThis.fetch = originalFetch;
    }
  });

  it("后台异步 Cognitive 活动使顶栏处于 thinking 时不在聊天流底部挂虚假思考气泡；仅前台轮次 thinking 时显示思考气泡", () => {
    renderReadyChat({
      voiceState: "ready",
      companionStatus: {
        state: "thinking",
        label: "正在思考",
        description: "正在整理分析。",
        wakeMode: "followup",
        wakeLabel: "无需再唤醒",
        manualToggleRevision: null
      }
    });
    expect(container.querySelector(".chat-message--thinking")).toBeNull();

    renderReadyChat({
      voiceState: "thinking",
      companionStatus: {
        state: "thinking",
        label: "正在思考",
        description: "正在准备回复。",
        wakeMode: "followup",
        wakeLabel: "无需再唤醒",
        manualToggleRevision: null
      }
    });
    expect(container.querySelector(".chat-message--thinking")).not.toBeNull();
  });

  it("阻断态支持按 Escape 收起聊天窗口并支持顶部栏拖拽移动", () => {
    const chatBridge = (window as Window & {
      companionChat?: {
        setChatMode?: ReturnType<typeof vi.fn>;
        startChatDrag?: ReturnType<typeof vi.fn>;
        moveChatDrag?: ReturnType<typeof vi.fn>;
        endChatDrag?: ReturnType<typeof vi.fn>;
      };
    }).companionChat!;
    useBootstrapStatusMock.mockReturnValue({
      status: "blocked",
      reason: "uninitialized",
      retry: vi.fn()
    });
    act(() => {
      root.render(<ChatApp />);
    });

    const header = container.querySelector(".bootstrap-blocked-header") as HTMLElement;
    act(() => {
      header.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true, button: 0, screenX: 100, screenY: 100 }));
      header.dispatchEvent(new MouseEvent("pointermove", { bubbles: true, button: 0, screenX: 140, screenY: 130 }));
      header.dispatchEvent(new MouseEvent("pointerup", { bubbles: true, button: 0, screenX: 140, screenY: 130 }));
    });
    expect(chatBridge.startChatDrag).toHaveBeenCalledWith({ screenX: 100, screenY: 100 });
    expect(chatBridge.moveChatDrag).toHaveBeenCalledWith({ screenX: 140, screenY: 130 });
    expect(chatBridge.endChatDrag).toHaveBeenCalledOnce();

    act(() => {
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    expect(chatBridge.setChatMode).toHaveBeenCalledWith("collapsed");
  });

  it("上翻历史后收起再展开聊天窗会保留并累加折叠期间到达的新助手消息未读数", () => {
    const baseMessages = [
      { id: "u1", role: "user" as const, senderName: "我", text: "你好", createdAt: 10 },
      { id: "a1", role: "assistant" as const, senderName: "火花", text: "在呢", createdAt: 20 }
    ];
    const runtime = renderReadyChat({
      state: {
        ...emptyTurnSubmissionState,
        companionName: "火花",
        draftAssistantText: "",
        messages: baseMessages
      }
    });

    const list = container.querySelector(".chat-message-list") as HTMLElement;
    Object.defineProperty(list, "scrollHeight", { configurable: true, value: 1000 });
    Object.defineProperty(list, "clientHeight", { configurable: true, value: 400 });
    list.scrollTop = 80;
    act(() => {
      list.dispatchEvent(new Event("scroll", { bubbles: true }));
    });

    // 展开时收到第 1 条新助手消息 -> 未读 1 条。
    runtime.state = {
      ...runtime.state,
      messages: [
        ...baseMessages,
        { id: "a2", role: "assistant" as const, senderName: "火花", text: "展开期消息", createdAt: 30 }
      ]
    };
    act(() => {
      root.render(<ChatApp />);
    });
    expect(container.textContent).toContain("回到底部（1 条新消息）");

    // 收起聊天窗，折叠期间再到达第 2 条新助手消息，重新展开后累计显示 2 条新消息。
    act(() => {
      chatModeRequestListener?.("collapsed");
    });
    runtime.state = {
      ...runtime.state,
      messages: [
        ...runtime.state.messages,
        { id: "a3", role: "assistant" as const, senderName: "火花", text: "折叠期消息", createdAt: 40 }
      ]
    };
    act(() => {
      root.render(<ChatApp />);
      chatModeRequestListener?.("expanded");
    });
    expect(container.textContent).toContain("回到底部（2 条新消息）");
  });

  it("只在空闲时显示来自提醒快照的改期问题，聊天输入仍然可用", () => {
    const { workspace } = renderReadyChat();
    const updated = { ...workspace, reminderSnapshot: snapshot };
    renderReadyChat({ workspace: updated });
    expect(container.textContent).toContain("要同步调整提醒吗");
    expect(container.querySelector("textarea")).not.toBeNull();
    renderReadyChat({ workspace: updated, voiceState: "listening" });
    expect(container.textContent).not.toContain("要同步调整提醒吗");
  });

  function renderReadyChat(
    runtimeOverrides: Partial<TestChatRuntime> = {},
    options: { expand?: boolean } = {}
  ) {
    const runtime: TestChatRuntime = {
      state: {
        messages: [],
        draftAssistantText: "",
        companionName: "火花",
        turnSubmissionsRevision: -1,
        finalizedSubmissionIds: new Set<string>()
      },
      textSubmitError: null,
      materialMutationError: null,
      submitText: vi.fn(async () => undefined),
      addStagedMaterials: vi.fn<(_: unknown[]) => Promise<StagedMaterialMutationResult>>()
        .mockResolvedValue(makeStagedMutationResult()),
      removeMaterialItem: vi.fn<(_: string) => Promise<void>>().mockResolvedValue(undefined),
      refreshMaterialContext: vi.fn(async () => undefined),
      forgetRecentMaterial: vi.fn(async () => undefined),
      editTurnSubmission: vi.fn(async () => undefined),
      deleteTurnSubmission: vi.fn(async () => undefined),
      resumeTurnSubmission: vi.fn(async () => undefined),
      retryTurnSubmission: vi.fn(async () => undefined),
      voiceState: "ready",
      companionStatus: { state: "waiting_wake", label: "等待唤醒", description: "叫我一声，再开始语音聊天。",
        wakeMode: "wake_required", wakeLabel: "需要唤醒", manualToggleRevision: null },
      liveTranscript: "",
      workspace: {
        activitySnapshot: { revision: 0, runtime_id: "", active: [], recent: [] },
        reminderSnapshot: { revision: 0, runtime_id: "", active: [], recent: [] },
        requestingActivityIds: new Set<string>(),
        requestingReminderIds: new Set<string>(),
        errors: { activity: null, reminder: null },
        runtimeRestartMessage: null,
        enabledSkills: [],
        requestCancelActivity: vi.fn(async () => undefined),
        requestUpdateReminder: vi.fn(async () => undefined),
        requestCancelReminder: vi.fn(async () => undefined),
        requestDismissReminders: vi.fn(async () => undefined),
        openActivityDetail: vi.fn()
      },
      materialContext: null,
      ...runtimeOverrides,
      submitWorkInteractionAction: runtimeOverrides.submitWorkInteractionAction
        ?? vi.fn(async () => undefined)
    };

    useBootstrapStatusMock.mockReturnValue({
      status: "ready",
      reason: null,
      retry: vi.fn()
    });
    useChatRuntimeMock.mockReturnValue(runtime);

    act(() => {
      root.render(<ChatApp />);
    });

    if (options.expand ?? true) {
      act(() => chatModeRequestListener?.("expanded"));
    }

    return runtime;
  }
});

type TestChatRuntime = ChatRuntime & {
  materialContext: MaterialContextSnapshot | null;
};

function makeMaterialItem(
  overrides: Partial<MaterialContextSnapshot["turn_material_context"]["staged_materials"][number]> = {}
): MaterialContextSnapshot["turn_material_context"]["staged_materials"][number] {
  return {
    material_id: "material-test",
    turn_id: "turn-test",
    kind: "dragged_file",
    source: "drag_drop",
    display_name: "report.md",
    path: "G:\\docs\\report.md",
    node_kind: "file",
    created_at: "2026-06-27T10:00:00+08:00",
    media_class: "text",
    ...overrides
  };
}

function makeStagedMutationResult(
  input: {
    feedback?: ChatMaterialFeedback | null;
    stagedMaterials?: MaterialContextSnapshot["turn_material_context"]["staged_materials"];
  } = {}
): StagedMaterialMutationResult {
  return {
    feedback: input.feedback ?? null,
    materialContext: {
      revision: 1,
      turn_material_context: {
        staged_materials: input.stagedMaterials ?? [],
        active: null
      },
      recent_materials: []
    }
  };
}
