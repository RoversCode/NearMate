// @vitest-environment jsdom

import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ChatMessageList } from "./ChatMessageList";
import type { ChatState } from "./chatReducer";

afterEach(() => {
  vi.restoreAllMocks();
  cleanup();
});

const emptyTurnSubmissionState = {
  turnSubmissionsRevision: -1,
  finalizedSubmissionIds: new Set<string>()
};

describe("ChatMessageList 阅读与定位", () => {
  const today = new Date().setHours(12, 0, 0, 0);
  const yesterday = new Date(today);
  yesterday.setDate(yesterday.getDate() - 1);
  const history: ChatState = {
    ...emptyTurnSubmissionState, draftAssistantText: "还在生成", companionName: "火花",
    messages: [
      { id: "m1", role: "user", senderName: "我", text: "昨天的链接", createdAt: yesterday.getTime() },
      { id: "m2", role: "assistant", senderName: "火花", text: "https://example.org/" + "test".repeat(30), createdAt: today },
      { id: "m3", role: "user", senderName: "我", text: "收到了", createdAt: today + 5000 }
    ]
  };
  const chat = <ChatMessageList state={history} companionAvatarUrl="chat.png" userAvatarUrl="me.png" />;

  it("跨日对话按本地日期分段，草稿不重复插入同一天的日期", () => {
    render(chat);
    expect(screen.getAllByLabelText("消息日期").map(node => node.textContent)).toEqual(["昨天", "今天"]);
  });

  it("连续短句只提供一个时间锚点，隔一段时间重新开聊时再显示时间", () => {
    const second = history.messages[1];
    const messages = [0, 1, 2, 32].map((minutes, index) => ({
      ...second, id: String(index), createdAt: today + minutes * 60000
    }));
    render(<ChatMessageList state={{ ...history, messages, draftAssistantText: "" }}
      companionAvatarUrl="chat.png" userAvatarUrl="me.png" />);
    expect(screen.getAllByLabelText("消息日期")).toHaveLength(1);
    expect(screen.getAllByLabelText("对话时间").map(node => node.textContent)).toEqual(["12:00", "12:32"]);
  });

  it("仅已完成的消息提供复制，长链接按原文复制，剪贴板拒绝时不会误报成功", async () => {
    const writeText = vi.fn().mockResolvedValueOnce(undefined).mockRejectedValueOnce(new Error("denied"));
    Object.assign(navigator, { clipboard: { writeText } });
    render(chat);
    const buttons = screen.getAllByRole("button", { name: "复制消息" });
    expect(buttons).toHaveLength(3);
    fireEvent.click(buttons[1]);
    await screen.findByText("已复制");
    expect(writeText).toHaveBeenCalledWith(history.messages[1].text);
    fireEvent.click(buttons[0]);
    await screen.findByText("复制失败");
    expect(writeText).toHaveBeenCalledTimes(2);
  });

  it("布局变化跟随末尾，上翻后不被详情开合或输入框增高拉走", () => {
    let resize: () => void = () => {};
    const disconnect = vi.fn();
    vi.stubGlobal("ResizeObserver", class {
      constructor(callback: () => void) { resize = callback; }
      observe() {}
      disconnect = disconnect;
    });
    try {
      const { unmount } = render(chat);
      const list = screen.getByRole("region", { name: "聊天记录" });
      Object.defineProperties(list, {
        scrollHeight: { configurable: true, value: 1000 },
        clientHeight: { configurable: true, value: 300 }
      });
      resize();
      expect(list.scrollTop).toBe(1000);
      list.scrollTop = 40;
      fireEvent.scroll(list);
      resize();
      expect(list.scrollTop).toBe(40);
      unmount();
      expect(disconnect).toHaveBeenCalled();
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

describe("ChatMessageList taskResult card", () => {
  it("用户消息以可折叠卡展示选中文档引用", () => {
    const { container } = render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          messages: [{
            id: "user-1",
            role: "user",
            senderName: "master",
            text: "这里是什么意思？",
            createdAt: 0,
            references: [{ displayName: "选中文本.txt", text: "被引用的完整短文本" }]
          }],
          draftAssistantText: "",
          companionName: "火花"
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    expect(screen.getByText("选中文本.txt")).toBeTruthy();
    expect(screen.getByText("被引用的完整短文本")).toBeTruthy();
    expect(container.querySelector("details")).not.toBeNull();
  });
  it("渲染 task_result 结果卡并提供复制按钮反馈", async () => {
    Object.assign(navigator, {
      clipboard: {
        writeText: vi.fn()
      }
    });
    const state: ChatState = {
      ...emptyTurnSubmissionState,
      companionName: "火花",
      draftAssistantText: "",
      messages: [
        {
          id: "taskResult-1",
          role: "assistant",
          kind: "task_result",
          senderName: "火花",
          text: "",
          createdAt: 10,
          taskResult: {
            activityId: "taskResult-1",
            status: "completed",
            goal: "总结这些材料",
            contentText: "这是整理好的正文。",
            sourceMaterials: ["report.pdf"],
            outputPaths: []
          }
        }
      ]
    };

    render(
      <ChatMessageList
        state={state}
        companionAvatarUrl="data:image/png;base64,a"
        userAvatarUrl="data:image/png;base64,b"
      />
    );

    expect(screen.getByText("总结这些材料")).toBeTruthy();
    expect(screen.getByText("这是整理好的正文。")).toBeTruthy();
    expect(screen.getByText("report.pdf")).toBeTruthy();
    const copyButton = screen.getByRole("button", { name: "复制结果" });
    expect(copyButton).toBeTruthy();
    fireEvent.click(copyButton);
    await waitFor(() => expect(screen.getByRole("status").textContent).toBe("已复制"));
  });

  it("无材料创作结果不渲染来源区域", () => {
    const state: ChatState = {
      ...emptyTurnSubmissionState,
      companionName: "火花",
      draftAssistantText: "",
      messages: [
        {
          id: "taskResult-poem",
          role: "assistant",
          kind: "task_result",
          senderName: "火花",
          text: "月照花间露，风来竹外声。",
          createdAt: 10,
          taskResult: {
            activityId: "taskResult-poem",
            status: "completed",
            goal: "写一首关于春夜的古诗",
            contentText: "月照花间露，风来竹外声。",
            sourceMaterials: [],
            outputPaths: []
          }
        }
      ]
    };

    const { container } = render(
      <ChatMessageList
        state={state}
        companionAvatarUrl="data:image/png;base64,a"
        userAvatarUrl="data:image/png;base64,b"
      />
    );

    expect(screen.getByText("写一首关于春夜的古诗")).toBeTruthy();
    expect(container.querySelector(".chat-task-result-sources")).toBeNull();
  });

  it("交付文件通过受控回调打开所在文件夹", () => {
    const onOpenOutputPath = vi.fn(async () => undefined);
    render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "taskResult-file",
            role: "assistant",
            kind: "task_result",
            senderName: "火花",
            text: "已生成文件。",
            createdAt: 10,
            taskResult: {
              activityId: "taskResult-file",
              status: "completed",
              goal: "生成报告",
              contentText: "已生成文件。",
              sourceMaterials: [],
              outputPaths: ["G:\\NearMate Workspace\\report.md"]
            }
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onOpenOutputPath={onOpenOutputPath}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "打开 report.md 所在文件夹" }));
    expect(onOpenOutputPath).toHaveBeenCalledWith("G:\\NearMate Workspace\\report.md");
  });

  it("权限卡把允许决定提交给回答端口并在 resolved 后收口", async () => {
    const onAnswerInteraction = vi.fn(async () => undefined);
    const interaction = {
      requestId: "permission-a",
      activityId: "activity-a",
      kind: "permission" as const,
      toolName: "Bash",
      inputData: { command: "ffmpeg -i input.wav output.mp3" },
      questions: [],
      actionSummary: "运行完成当前任务所需的命令",
      grantScope: "activity" as const,
      status: "pending" as const
    };
    const { rerender } = render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "agent-interaction-permission-a",
            role: "assistant",
            kind: "agent_interaction",
            senderName: "火花",
            text: "",
            createdAt: 10,
            agentInteraction: interaction
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onAnswerInteraction={onAnswerInteraction}
      />
    );

    expect(screen.getByText("运行完成当前任务所需的命令")).toBeTruthy();
    const operationDetails = screen.getByText("查看操作详情").closest("details");
    expect(operationDetails?.open).toBe(false);

    fireEvent.click(screen.getByRole("button", { name: "授权本次任务" }));
    await waitFor(() => expect(onAnswerInteraction).toHaveBeenCalledWith({
      requestId: "permission-a",
      kind: "permission",
      outcome: "allow"
    }));

    rerender(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "agent-interaction-permission-a",
            role: "assistant",
            kind: "agent_interaction",
            senderName: "火花",
            text: "",
            createdAt: 10,
            agentInteraction: { ...interaction, status: "resolved", outcome: "allowed" }
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onAnswerInteraction={onAnswerInteraction}
      />
    );
    expect(screen.getByText("本次任务已授权")).toBeTruthy();
  });

  it("资料问题卡提交问题正文到答案映射", async () => {
    const onAnswerInteraction = vi.fn(async () => undefined);
    render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "agent-interaction-question-a",
            role: "assistant",
            kind: "agent_interaction",
            senderName: "火花",
            text: "",
            createdAt: 10,
            agentInteraction: {
              requestId: "question-a",
              activityId: "activity-a",
              kind: "question",
              toolName: "AskUserQuestion",
              inputData: {},
              questions: [{
                header: "格式",
                question: "输出格式？",
                options: [{ label: "MP3", description: "兼容性更好" }],
                multiSelect: false
              }],
              status: "pending"
            }
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onAnswerInteraction={onAnswerInteraction}
      />
    );

    fireEvent.click(screen.getByRole("radio", { name: /MP3/ }));
    fireEvent.click(screen.getByRole("button", { name: "提交回答" }));
    await waitFor(() => expect(onAnswerInteraction).toHaveBeenCalledWith({
      requestId: "question-a",
      kind: "question",
      messageText: "我对当前工作的补充回答：\n- 输出格式？：MP3"
    }));
  });

  it("用户正文中的长 URL 截短显示，并通过 preload 打开完整目标", () => {
    const openExternalUrl = vi.fn(async () => undefined);
    const url = "https://example.com/reports/2026/very-long-path-name?source=desktop&section=summary";
    (window as Window & { companionChat?: unknown }).companionChat = {
      openExternalUrl,
      reportDiagnostic: vi.fn(),
      runtime: {
        controlGateway: {
          httpBaseUrl: "http://127.0.0.1:8765",
          websocketUrl: "ws://127.0.0.1:8765/ws/control"
        }
      }
    };

    render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "user-url",
            role: "user",
            senderName: "master",
            text: `请总结 ${url}。`,
            createdAt: 10
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    const link = screen.getByRole("link") as HTMLButtonElement;
    expect(link.getAttribute("href")).toBeNull();
    expect(link.title).toBe(url);
    expect(link.textContent).toContain("…");
    expect(link.textContent).not.toBe(url);
    fireEvent.click(link);
    expect(openExternalUrl).toHaveBeenCalledWith(url);
    delete (window as Window & { companionChat?: unknown }).companionChat;
  });

  it("链接边界保留 URL 自身括号并排除外部反引号", () => {
    const openExternalUrl = vi.fn(async () => undefined);
    (window as Window & { companionChat?: unknown }).companionChat = {
      openExternalUrl,
      reportDiagnostic: vi.fn(),
      runtime: {
        controlGateway: {
          httpBaseUrl: "http://127.0.0.1:8765",
          websocketUrl: "ws://127.0.0.1:8765/ws/control"
        }
      }
    };
    const pairedUrl = "https://en.wikipedia.org/wiki/Foo_(bar)";

    render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "user-url-brackets",
            role: "user",
            senderName: "master",
            text: `查看 ${pairedUrl}，再看 https://example.com/report\`后续`,
            createdAt: 10
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    const pairedLink = screen.getByTitle(pairedUrl);
    expect(screen.getByTitle("https://example.com/report")).toBeTruthy();
    fireEvent.click(pairedLink);
    expect(openExternalUrl).toHaveBeenCalledWith(pairedUrl);
    delete (window as Window & { companionChat?: unknown }).companionChat;
  });

  it.each([
    { platform: "Win32", hint: "Ctrl+Enter", keys: { ctrlKey: true } },
    { platform: "MacIntel", hint: "⌘Enter", keys: { metaKey: true } }
  ])("$platform 上 paused 待发文本支持原位编辑、恢复和删除", async ({ platform, hint, keys }) => {
    vi.spyOn(window.navigator, "platform", "get").mockReturnValue(platform);
    const submissionId = "00000000-0000-4000-8000-000000000211";
    const onEdit = vi.fn(async () => undefined);
    const onDelete = vi.fn(async () => undefined);
    const onResume = vi.fn(async () => undefined);
    render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: `turn-submission-${submissionId}`,
            role: "user",
            senderName: "master",
            text: "原正文",
            createdAt: 10,
            submissionId,
            submissionState: "paused",
            submissionError: null,
            submissionAcknowledged: true
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onEditTurnSubmission={onEdit}
        onDeleteTurnSubmission={onDelete}
        onResumeTurnSubmission={onResume}
      />
    );

    expect(screen.getByText("语音输入优先，已暂停")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "编辑待发文本" }));
    const editor = screen.getByRole("textbox", { name: "编辑待发文本" }) as HTMLTextAreaElement;
    expect(document.activeElement).toBe(editor);
    // Esc 放弃修改并返回常规气泡。
    fireEvent.change(editor, { target: { value: "临时放弃内容" } });
    fireEvent.keyDown(editor, { key: "Escape" });
    expect(screen.queryByRole("textbox", { name: "编辑待发文本" })).toBeNull();
    expect(onEdit).not.toHaveBeenCalled();

    // 重新编辑并使用对应平台的快捷键保存。
    fireEvent.click(screen.getByRole("button", { name: "编辑待发文本" }));
    const reopenedEditor = screen.getByRole("textbox", { name: "编辑待发文本" });
    fireEvent.change(reopenedEditor, { target: { value: "修改后的正文" } });
    expect(screen.getByText(`${hint} 保存 · Esc 取消`)).toBeTruthy();
    fireEvent.keyDown(reopenedEditor, { key: "Enter", ...keys });
    await waitFor(() => expect(onEdit).toHaveBeenCalledWith(submissionId, "修改后的正文"));

    fireEvent.click(screen.getByRole("button", { name: "恢复发送" }));
    await waitFor(() => expect(onResume).toHaveBeenCalledWith(submissionId));
    // 删除待发文本采用原位二次点击确认，防误触丢稿。
    fireEvent.click(screen.getByRole("button", { name: "删除待发文本" }));
    expect(onDelete).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认删除待发文本" }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledWith(submissionId));
  });

  it("failed 待发文本展示 Backend 错误并提供重试", async () => {
    const submissionId = "00000000-0000-4000-8000-000000000212";
    const onRetry = vi.fn(async () => undefined);
    render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: `turn-submission-${submissionId}`,
            role: "user",
            senderName: "master",
            text: "失败正文",
            createdAt: 10,
            submissionId,
            submissionState: "failed",
            submissionError: "现场环境读取失败，请重试。",
            submissionAcknowledged: true
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onRetryTurnSubmission={onRetry}
      />
    );

    expect(screen.getByText("现场环境读取失败，请重试。")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "重试发送" }));
    await waitFor(() => expect(onRetry).toHaveBeenCalledWith(submissionId));
  });

  it("普通助手回复中的链接也可安全点击，思考态展示非持久化占位气泡", () => {
    const openExternalUrl = vi.fn(async () => undefined);
    (window as Window & { companionChat?: unknown }).companionChat = {
      openExternalUrl,
      reportDiagnostic: vi.fn(),
      runtime: {
        controlGateway: {
          httpBaseUrl: "http://127.0.0.1:8765",
          websocketUrl: "ws://127.0.0.1:8765/ws/control"
        }
      }
    };
    render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "assistant-url",
            role: "assistant",
            senderName: "火花",
            text: "请查看 https://example.com/docs 了解详情。",
            createdAt: 10
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        isThinking
      />
    );

    const link = screen.getByRole("link", { name: "https://example.com/docs" });
    fireEvent.click(link);
    expect(openExternalUrl).toHaveBeenCalledWith("https://example.com/docs");
    expect(screen.getByText("正在思考")).toBeTruthy();
    delete (window as Window & { companionChat?: unknown }).companionChat;
  });

  it("结果卡支持长正文折叠展开、已取消态徽章与打开目录失败反馈", async () => {
    const longText = "这是一段很长的交付报告。".repeat(45);
    const onOpenOutputPath = vi.fn(async () => { throw new Error("missing"); });
    const writeText = vi.fn(async () => undefined);
    Object.assign(navigator, { clipboard: { writeText } });

    render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [
            {
              id: "taskResult-long",
              role: "assistant",
              kind: "task_result",
              senderName: "火花",
              text: longText,
              createdAt: 10,
              taskResult: {
                activityId: "taskResult-long",
                status: "completed",
                goal: "长篇总结",
                contentText: longText,
                sourceMaterials: [],
                outputPaths: ["G:\\NearMate Workspace\\long.md"]
              }
            },
            {
              id: "taskResult-cancel",
              role: "assistant",
              kind: "task_result",
              senderName: "火花",
              text: "已按要求取消",
              createdAt: 20,
              taskResult: {
                activityId: "taskResult-cancel",
                status: "cancelled",
                goal: "取消的任务",
                contentText: "已按要求取消",
                sourceMaterials: [],
                outputPaths: []
              }
            }
          ]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onOpenOutputPath={onOpenOutputPath}
      />
    );

    expect(screen.getByText("已取消")).toBeTruthy();
    const expandToggle = screen.getByRole("button", { name: "展开全部" });
    fireEvent.click(expandToggle);
    expect(screen.getByRole("button", { name: "收起内容" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "复制 long.md 路径" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("G:\\NearMate Workspace\\long.md"));

    fireEvent.click(screen.getByRole("button", { name: "打开 long.md 所在文件夹" }));
    await waitFor(() => expect(screen.getByText("无法打开所在文件夹，文件可能已移动或删除")).toBeTruthy());
  });

  it("资料问题单选支持再次点击取消，展示未填题数，拒绝收口保留原摘要", async () => {
    const onAnswerInteraction = vi.fn(async () => undefined);
    const { rerender } = render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "agent-interaction-q2",
            role: "assistant",
            kind: "agent_interaction",
            senderName: "火花",
            text: "",
            createdAt: 10,
            agentInteraction: {
              requestId: "question-b",
              activityId: "activity-b",
              kind: "question",
              toolName: "AskUserQuestion",
              inputData: {},
              questions: [{
                header: "格式",
                question: "导出格式？",
                options: [{ label: "PDF", description: "适合打印" }],
                multiSelect: false
              }],
              status: "pending"
            }
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onAnswerInteraction={onAnswerInteraction}
      />
    );

    expect(screen.getByText("还有 1 题未填写")).toBeTruthy();
    const radio = screen.getByRole("radio", { name: /PDF/ }) as HTMLInputElement;
    fireEvent.click(radio);
    expect(radio.checked).toBe(true);
    expect(screen.queryByText("还有 1 题未填写")).toBeNull();

    // 再次点击已选单选可收回选中态。
    fireEvent.click(radio);
    expect(radio.checked).toBe(false);
    expect(screen.getByText("还有 1 题未填写")).toBeTruthy();

    // 取消任务需原位二次确认。
    fireEvent.click(screen.getByRole("button", { name: "取消任务" }));
    expect(onAnswerInteraction).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "确认取消任务" }));
    await waitFor(() => expect(onAnswerInteraction).toHaveBeenCalledWith({
      requestId: "question-b",
      kind: "question",
      messageText: "取消当前这项工作。"
    }));

    rerender(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "agent-interaction-p2",
            role: "assistant",
            kind: "agent_interaction",
            senderName: "火花",
            text: "",
            createdAt: 10,
            agentInteraction: {
              requestId: "perm-b",
              activityId: "activity-b",
              kind: "permission",
              toolName: "Bash",
              inputData: {},
              questions: [],
              actionSummary: "运行整理脚本",
              grantScope: "activity",
              status: "resolved",
              outcome: "denied"
            }
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    const resolvedCard = screen.getByText("已取消这项任务").closest("section")!;
    expect(resolvedCard.getAttribute("data-outcome")).toBe("negative");
    expect(resolvedCard.textContent).toContain("运行整理脚本");
  });

  it("上翻查看历史时收到新助手消息不拉回底部并展示回底胶囊，自己发新消息会主动回底", () => {
    const initialMessages = [
      { id: "u1", role: "user" as const, senderName: "我", text: "你好", createdAt: 10 },
      { id: "a1", role: "assistant" as const, senderName: "火花", text: "在呢", createdAt: 20 }
    ];
    const { container, rerender } = render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: initialMessages
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    const list = container.querySelector(".chat-message-list") as HTMLElement;
    Object.defineProperty(list, "scrollHeight", { configurable: true, value: 1000 });
    Object.defineProperty(list, "clientHeight", { configurable: true, value: 400 });
    list.scrollTop = 100;
    fireEvent.scroll(list);

    rerender(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [
            ...initialMessages,
            { id: "a2", role: "assistant" as const, senderName: "火花", text: "新回复", createdAt: 30 }
          ]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    expect(list.scrollTop).toBe(100);
    expect(screen.getByRole("button", { name: "回到底部（1 条新消息）" })).toBeTruthy();

    rerender(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [
            ...initialMessages,
            { id: "a2", role: "assistant" as const, senderName: "火花", text: "新回复", createdAt: 30 },
            { id: "u2", role: "user" as const, senderName: "我", text: "我的新问题", createdAt: 40 }
          ]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    expect(list.scrollTop).toBe(1000);
    expect(screen.queryByRole("button", { name: /回到底部/ })).toBeNull();
  });

  it("助手消息中的 Markdown 链接、加粗与括号句号边界都能解析出干净的 URL", () => {
    const { container } = render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [{
            id: "a-markdown-links",
            role: "assistant",
            senderName: "火花",
            text: [
              "官网：[https://example.com](https://example.com)",
              "紧跟中文：[官网](https://example.com/home)已更新，(https://example.com/path_(1))可参考",
              "词条：[Python](https://en.wikipedia.org/wiki/Python_(programming_language))",
              "无空格多链：请访问**https://a.example.com**或**https://b.example.com**查看",
              "强调：**https://example.org/guide**是入口，(详见 https://example.net/docs.)"
            ].join("\n"),
            createdAt: 10
          }]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    const links = screen.getAllByRole("link");
    expect(links.map(link => link.getAttribute("title"))).toEqual([
      "https://example.com",
      "https://example.com",
      "https://example.com/home",
      "https://example.com/path_(1)",
      "https://en.wikipedia.org/wiki/Python_(programming_language)",
      "https://a.example.com",
      "https://b.example.com",
      "https://example.org/guide",
      "https://example.net/docs"
    ]);
    const bubbleText = container.querySelector(".chat-bubble")?.textContent ?? "";
    expect(bubbleText).toContain(")已更新");
    expect(bubbleText).toContain(")可参考");
    expect(bubbleText).toContain("**或**");
  });

  it("点击回到底部瞬时贴底且后续流式回复持续跟随，不会因平滑滚动首帧 onScroll 掉出跟随态", () => {
    const initialMessages = [
      { id: "u1", role: "user" as const, senderName: "我", text: "你好", createdAt: 10 },
      { id: "a1", role: "assistant" as const, senderName: "火花", text: "在呢", createdAt: 20 }
    ];
    const { container, rerender } = render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: initialMessages
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    const list = container.querySelector(".chat-message-list") as HTMLElement & {
      scrollTo?: (options: ScrollToOptions) => void;
    };
    // 模拟真实浏览器的异步 smooth scrollTo：调用瞬间不会立刻把 scrollTop 改到 scrollHeight。
    list.scrollTo = vi.fn();
    Object.defineProperty(list, "scrollHeight", { configurable: true, value: 1200 });
    Object.defineProperty(list, "clientHeight", { configurable: true, value: 400 });
    list.scrollTop = 120;
    fireEvent.scroll(list);

    rerender(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [
            ...initialMessages,
            { id: "a2", role: "assistant" as const, senderName: "火花", text: "第一段", createdAt: 30 }
          ]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "回到底部（1 条新消息）" }));
    expect(list.scrollTop).toBe(1200);
    fireEvent.scroll(list);
    expect(screen.queryByRole("button", { name: /回到底部/ })).toBeNull();

    // 后续流式内容继续增高 scrollHeight 时必须持续自动贴底。
    Object.defineProperty(list, "scrollHeight", { configurable: true, value: 1500 });
    rerender(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "流式回复继续输出中",
          messages: [
            ...initialMessages,
            { id: "a2", role: "assistant" as const, senderName: "火花", text: "第一段", createdAt: 30 }
          ]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
      />
    );
    expect(list.scrollTop).toBe(1500);
  });

  it("资料问题卡防同步双击，预约返回后保持等待后台接收锁定态，待发项失败后自动解锁允许重提；待发气泡删除保持同一按钮焦点", async () => {
    let resolveSubmit!: () => void;
    const onAnswerInteraction = vi.fn(
      () => new Promise<void>(resolve => {
        resolveSubmit = resolve;
      })
    );
    const onDeleteTurnSubmission = vi.fn(async () => undefined);
    const questionMessage = {
      id: "agent-interaction-lock",
      role: "assistant" as const,
      kind: "agent_interaction" as const,
      senderName: "火花",
      text: "",
      createdAt: 10,
      agentInteraction: {
        requestId: "question-lock",
        activityId: "activity-lock",
        kind: "question" as const,
        toolName: "AskUserQuestion",
        inputData: {},
        questions: [{
          header: "格式",
          question: "导出格式？",
          options: [{ label: "PDF", description: "适合打印" }],
          multiSelect: false
        }],
        status: "pending" as const
      }
    };
    const expectedAnswerText = "我对当前工作的补充回答：\n- 导出格式？：PDF";

    const { rerender } = render(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [questionMessage]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onAnswerInteraction={onAnswerInteraction}
        onDeleteTurnSubmission={onDeleteTurnSubmission}
      />
    );

    fireEvent.click(screen.getByRole("radio", { name: /PDF/ }));
    const submitButton = screen.getByRole("button", { name: "提交回答" }) as HTMLButtonElement;
    // 同一事件循环同步连点两次，只触发一次提交。
    fireEvent.click(submitButton);
    fireEvent.click(submitButton);
    expect(onAnswerInteraction).toHaveBeenCalledTimes(1);

    // 预约完成后转入排队态（interaction.status 仍为 pending），按钮保持锁定防重复塞队。
    rerender(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [
            questionMessage,
            {
              id: "sub-1",
              role: "user",
              senderName: "我",
              text: expectedAnswerText,
              createdAt: 20,
              submissionId: "00000000-0000-4000-8000-000000000301",
              submissionState: "queued",
              submissionAcknowledged: true
            }
          ]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onAnswerInteraction={onAnswerInteraction}
        onDeleteTurnSubmission={onDeleteTurnSubmission}
      />
    );
    resolveSubmit();
    const lockedButton = await screen.findByRole("button", { name: "已提交，等待后台接收…" }) as HTMLButtonElement;
    expect(lockedButton.disabled).toBe(true);

    // 验证待发气泡原位二次确认保持同一个 <button> 元素实例，不丢失键盘焦点。
    const deleteButton = screen.getByRole("button", { name: "删除待发文本" }) as HTMLButtonElement;
    deleteButton.focus();
    expect(document.activeElement).toBe(deleteButton);
    fireEvent.click(deleteButton);
    const armedDeleteButton = screen.getByRole("button", { name: "确认删除待发文本" }) as HTMLButtonElement;
    expect(armedDeleteButton).toBe(deleteButton);
    expect(document.activeElement).toBe(armedDeleteButton);

    // 若该待发项准备失败（submissionState = "failed"），资料问题卡自动解锁恢复可重新提交。
    rerender(
      <ChatMessageList
        state={{
          ...emptyTurnSubmissionState,
          companionName: "火花",
          draftAssistantText: "",
          messages: [
            questionMessage,
            {
              id: "sub-1",
              role: "user",
              senderName: "我",
              text: expectedAnswerText,
              createdAt: 20,
              submissionId: "00000000-0000-4000-8000-000000000301",
              submissionState: "failed",
              submissionAcknowledged: true
            }
          ]
        }}
        companionAvatarUrl="companion.png"
        userAvatarUrl="user.png"
        onAnswerInteraction={onAnswerInteraction}
        onDeleteTurnSubmission={onDeleteTurnSubmission}
      />
    );
    await waitFor(() => {
      const unlockedButton = screen.getByRole("button", { name: "提交回答" }) as HTMLButtonElement;
      expect(unlockedButton.disabled).toBe(false);
    });
  });
});
