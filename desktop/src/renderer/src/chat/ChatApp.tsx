import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";
import { X } from "lucide-react";
import companionAvatarUrl from "../../../../../assets/icon.png";
import userAvatarUrl from "../../../../../assets/user_icon.png";
import { BootstrapBlockedView } from "../components/BootstrapBlockedView";
import { useBootstrapStatus } from "../bootstrap/useBootstrapStatus";
import { MaterialShelf } from "../materials/MaterialShelf";
import { RecentMaterialShelf } from "../materials/RecentMaterialShelf";
import { MaterialFailureReportCard } from "./MaterialFailureReportCard";
import { ChatDockShell, type ChatDockMode } from "./ChatDockShell";
import {
  hasStagedManagedAsset,
  materialItemsFromFiles,
  normalizeCapturedMaterial
} from "./chatAttachments";
import { ChatComposer, type ChatComposerAttachment } from "./ChatComposer";
import { classifyComposerPaste } from "./chatPasteClient";
import { ChatMessageList, type ChatScrollState } from "./ChatMessageList";
import { ReminderAdjustmentCard } from "../components/ReminderAdjustment";
import { MemorySuggestion } from "./MemorySuggestion";
import { ChatStatusRail, type PendingActivityInteraction } from "./ChatStatusRail";
import { readMaterialFeedbackEvent } from "./chatMaterialFeedback";
import { ChatResizeHandles } from "./ChatResizeHandles";
import { useChatRuntime } from "./useChatRuntime";
import { createInitialCompanionStatusState, projectCompanionStatus } from "../companion/companionStatus";
import type { StagedMaterialMutationResult } from "./useChatRuntime";
import { useMaterialFeedback } from "./useMaterialFeedback";
import { useMaterialFailureReport } from "./useMaterialFailureReport";
import { useChatWindowDragGesture } from "./useChatWindowDragGesture";
import type { InteractionQuestionDraft } from "./BackgroundAgentInteractionCard";
import type { MaterialFailureReport } from "../../../shared/materialFeedback";
import type { ConsoleTarget } from "../../../shared/shellNavigation";

type BootstrapChatBridge = {
  reportDiagnostic?(level: "info" | "warn" | "error", message: string, details?: unknown): void;
  openConsole?(target: ConsoleTarget): void;
  setChatMode?(mode: ChatDockMode): void;
  getChatMode?(): Promise<ChatDockMode | null>;
  onChatModeRequested?(listener: (mode: ChatDockMode) => void): () => void;
  onFocusBackgroundAgentInteraction?(listener: (requestId: string) => void): () => void;
  startChatDrag?(point: { screenX: number; screenY: number }): void;
  moveChatDrag?(point: { screenX: number; screenY: number }): void;
  endChatDrag?(): void;
  startChatResize?(input: { edge: "n" | "e" | "s" | "w" | "ne" | "nw" | "se" | "sw"; screenX: number; screenY: number }): void;
  moveChatResize?(point: { screenX: number; screenY: number }): void;
  endChatResize?(): void;
  addStagedMaterials?(items: unknown[]): Promise<unknown>;
  prepareEnvironmentSnapshot?(): Promise<unknown>;
  openExternalUrl?(url: string): Promise<void>;
  showItemInFolder?(path: string): Promise<void>;
  onMaterialDeliveryFeedback?(listener: (payload: unknown) => void): () => void;
  getMaterialFailureReport?(): Promise<unknown>;
  onMaterialFailureReportChanged?(listener: (payload: unknown) => void): () => void;
  clearMaterialFailureReport?(): Promise<unknown>;
  captureClipboardImageMaterial?(): Promise<unknown>;
  createComposerTextMaterial?(text: string): Promise<unknown>;
  getPathForFile?(file: File): string;
  getMaterialThumbnail?(path: string): Promise<string | null>;
  runtime: {
    controlGateway: {
      httpBaseUrl: string;
    };
  };
};

/**
 * 判断当前文档焦点是否正停留在可输入控件中，防止权限卡定位抢占用户正在输入的焦点。
 *
 * Args:
 *   element: 当前处于聚焦状态的 DOM 元素。
 *
 * Returns:
 *   处于输入框、文本域或可编辑区域时返回 true。
 */
function isUserTypingElement(element: Element | null): boolean {
  if (!(element instanceof HTMLElement)) {
    return false;
  }
  const tagName = element.tagName;
  return tagName === "TEXTAREA" || tagName === "INPUT" || element.isContentEditable;
}

/**
 * ChatApp 是独立聊天窗口的 bootstrap gate。
 * 核心输入来自 window.companionChat；后端 ready 后才启动聊天 runtime，避免提前创建控制连接。
 *
 * @returns 未就绪或连接中时返回对应中文说明页；就绪后返回聊天界面。
 */
export function ChatApp() {
  const chatBridge = window.companionChat as BootstrapChatBridge | undefined;
  const bootstrapStatus = useBootstrapStatus(chatBridge?.runtime.controlGateway.httpBaseUrl);
  const blockedDragGesture = useChatWindowDragGesture({
    bridge: chatBridge,
    onClick() {
      return;
    }
  });

  useEffect(() => {
    if (bootstrapStatus.status === "ready") {
      return;
    }
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        chatBridge?.setChatMode?.("collapsed");
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [bootstrapStatus.status, chatBridge]);

  if (bootstrapStatus.status !== "ready") {
    const blockedReason = bootstrapStatus.status === "loading"
      ? "loading"
      : (bootstrapStatus.reason ?? "backend_unavailable");
    return (
      <BootstrapBlockedView
        reason={blockedReason}
        message={bootstrapStatus.message}
        windowLabel="聊天窗口"
        headerDragProps={blockedDragGesture}
        onRetry={bootstrapStatus.retry}
        onOpenConsole={chatBridge?.openConsole
          ? () => chatBridge.openConsole?.({ section: "settings" })
          : undefined}
        onClose={chatBridge?.setChatMode
          ? () => chatBridge.setChatMode?.("collapsed")
          : undefined}
        closeLabel="收起聊天窗口"
      />
    );
  }

  return <ChatReadyApp />;
}

/**
 * ChatReadyApp 渲染真正的聊天界面。
 * 运行时副作用由 useChatRuntime 托管，同时在窗口收起期间保活草稿、资料卡填答与滚动锚点。
 */
function ChatReadyApp() {
  const runtime = useChatRuntime();
  const companionStatus = runtime.companionStatus ?? projectCompanionStatus(createInitialCompanionStatusState(), []);
  const assistantOutputError = runtime.state.assistantOutputError ?? null;
  const chatBridge = window.companionChat;
  const [isDragActive, setIsDragActive] = useState(false);
  // 主进程创建窗口时已经保持隐藏；首帧使用展开布局可以避免 renderer 水合期间丢失输入区。
  // 真正可见前由 getChatMode/onChatModeRequested 写入主进程权威模式。
  const [chatMode, setChatMode] = useState<ChatDockMode>("expanded");
  const [chatModeHydrated, setChatModeHydrated] = useState(false);
  const [interactionFocusRequestId, setInteractionFocusRequestId] = useState<string | null>(null);
  const [highlightedInteractionId, setHighlightedInteractionId] = useState<string | null>(null);
  // 草稿与资料卡填答状态提升到外壳之外，确保收起再展开聊天窗不丢失用户正在输入的内容。
  const [composerDraft, setComposerDraft] = useState("");
  const draftCheckIn = useCallback((suggestion:string)=>{
    setComposerDraft(current=>current || suggestion);
  },[]);
  const [interactionDrafts, setInteractionDrafts] = useState<Record<string, InteractionQuestionDraft>>({});
  const [scrollToBottomSignal, setScrollToBottomSignal] = useState(0);
  const [dismissedFailureReport, setDismissedFailureReport] = useState<MaterialFailureReport | null>(null);
  const scrollStateRef = useRef<ChatScrollState | null>(null);
  // 长粘贴经 invoke 返回与主进程广播存在到达先后竞态，用此状态在短窗口内过滤同一次添加的重复成功回声，超时自动清理防残留。
  const longPasteBroadcastGuardRef = useRef<{
    inFlight: boolean;
    sawSuccessDuringFlight: boolean;
    suppressedText: string | null;
    expireTimerId: number | null;
  }>({
    inFlight: false,
    sawSuccessDuringFlight: false,
    suppressedText: null,
    expireTimerId: null
  });
  const materialFeedback = useMaterialFeedback();
  const materialFailureReport = useMaterialFailureReport(chatBridge);
  const collapseGesture = useChatWindowDragGesture({
    bridge: chatBridge,
    onClick() {
      return;
    }
  });

  const pendingInteractionsByActivityId = useMemo(() => {
    const map = new Map<string, PendingActivityInteraction>();
    for (const message of runtime.state.messages) {
      const interaction = message.agentInteraction;
      if (message.kind === "agent_interaction" && interaction && interaction.status === "pending") {
        map.set(interaction.activityId, {
          requestId: interaction.requestId,
          kind: interaction.kind
        });
      }
    }
    return map;
  }, [runtime.state.messages]);

  const handleInteractionDraftChange = useCallback((requestId: string, draft: InteractionQuestionDraft) => {
    setInteractionDrafts(current => ({ ...current, [requestId]: draft }));
  }, []);

  const handleScrollStateChange = useCallback((next: ChatScrollState) => {
    scrollStateRef.current = next;
  }, []);

  function clearLongPasteSuppression(): void {
    const guard = longPasteBroadcastGuardRef.current;
    if (guard.expireTimerId !== null) {
      window.clearTimeout(guard.expireTimerId);
      guard.expireTimerId = null;
    }
    guard.suppressedText = null;
  }

  useEffect(() => () => clearLongPasteSuppression(), []);

  useEffect(() => {
    // 交互卡收口后清理对应草稿，避免长期运行积累无用键值。
    const activePendingIds = new Set(
      runtime.state.messages
        .filter(message => message.agentInteraction?.status === "pending")
        .map(message => message.agentInteraction!.requestId)
    );
    setInteractionDrafts(current => {
      const entries = Object.entries(current).filter(([id]) => activePendingIds.has(id));
      return entries.length === Object.keys(current).length ? current : Object.fromEntries(entries);
    });
  }, [runtime.state.messages]);

  useEffect(() => {
    if (chatModeHydrated) {
      chatBridge?.setChatMode?.(chatMode);
    }
  }, [chatBridge, chatMode, chatModeHydrated]);

  useEffect(() => {
    let cancelled = false;
    const dispose = chatBridge?.onChatModeRequested?.((mode) => {
      setChatMode(mode);
      setChatModeHydrated(true);
    });
    const getChatMode = chatBridge?.getChatMode;
    if (getChatMode) {
      void getChatMode().then(mode => {
        if (!cancelled && mode) {
          setChatMode(mode);
          setChatModeHydrated(true);
        }
      });
    }
    return () => {
      cancelled = true;
      dispose?.();
    };
  }, [chatBridge]);

  function collapseChat(): void {
    setChatModeHydrated(true);
    setChatMode("collapsed");
    // 关闭是明确的用户动作，首帧水合尚未完成时也必须立即交给主进程隐藏窗口。
    chatBridge?.setChatMode?.("collapsed");
  }

  useEffect(() => {
    return chatBridge?.onFocusBackgroundAgentInteraction?.((requestId) => {
      setInteractionFocusRequestId(requestId);
      setChatMode("expanded");
    });
  }, [chatBridge]);

  useEffect(() => {
    if (highlightedInteractionId === null) {
      return;
    }
    const timer = window.setTimeout(() => setHighlightedInteractionId(null), 2400);
    return () => window.clearTimeout(timer);
  }, [highlightedInteractionId]);

  useEffect(() => {
    if (chatMode !== "expanded" || interactionFocusRequestId === null) {
      return;
    }

    const interactionCard = Array.from(
      document.querySelectorAll<HTMLElement>("[data-background-interaction-id]")
    ).find(element => element.dataset.backgroundInteractionId === interactionFocusRequestId);
    if (!interactionCard) {
      return;
    }

    // 仅在消息列表容器内部定位卡片，避免 element.scrollIntoView 牵动外层视口。
    const messageList = interactionCard.closest<HTMLElement>(".chat-message-list");
    if (messageList) {
      const cardRect = interactionCard.getBoundingClientRect();
      const listRect = messageList.getBoundingClientRect();
      const targetTop = messageList.scrollTop
        + (cardRect.top - listRect.top)
        - Math.max(0, (listRect.height - cardRect.height) / 2);
      if (typeof messageList.scrollTo === "function") {
        messageList.scrollTo({ top: Math.max(0, targetTop), behavior: "smooth" });
      } else {
        messageList.scrollTop = Math.max(0, targetTop);
      }
    }
    setHighlightedInteractionId(interactionFocusRequestId);
    // 用户正在输入框或表单中打字时绝不抢焦点，仅通过定位与高亮提示待处理卡片。
    if (!isUserTypingElement(document.activeElement)) {
      interactionCard.focus({ preventScroll: true });
    }
    setInteractionFocusRequestId(null);
  }, [chatMode, interactionFocusRequestId, runtime.state.messages]);

  useEffect(() => {
    return chatBridge?.onMaterialDeliveryFeedback?.((payload) => {
      try {
        const feedback = readMaterialFeedbackEvent(payload);
        const guard = longPasteBroadcastGuardRef.current;
        if (feedback.kind === "progress") {
          clearLongPasteSuppression();
        } else if (guard.inFlight && feedback.kind === "success") {
          guard.sawSuccessDuringFlight = true;
        } else if (
          feedback.kind === "success"
          && guard.suppressedText !== null
          && feedback.text === guard.suppressedText
        ) {
          clearLongPasteSuppression();
          return;
        }
        runtime.clearMaterialMutationError?.();
        materialFeedback.show(feedback, feedback.kind !== "progress");
      } catch (error) {
        chatBridge?.reportDiagnostic?.("warn", "materials.feedback_event_invalid", error);
      }
    });
  }, [chatBridge, materialFeedback.show, runtime.clearMaterialMutationError]);

  useEffect(() => {
    function clearDragActive(): void {
      setIsDragActive(false);
    }

    window.addEventListener("dragend", clearDragActive);
    window.addEventListener("drop", clearDragActive);
    window.addEventListener("blur", clearDragActive);
    return () => {
      window.removeEventListener("dragend", clearDragActive);
      window.removeEventListener("drop", clearDragActive);
      window.removeEventListener("blur", clearDragActive);
    };
  }, []);

  async function openPathInFolder(path: string): Promise<void> {
    if (!chatBridge?.showItemInFolder) {
      throw new Error("文件定位能力不可用");
    }
    await chatBridge.showItemInFolder(path);
  }

  async function addStagedMaterials(items: ChatComposerAttachment[]): Promise<StagedMaterialMutationResult> {
    if (items.length === 0) {
      throw new Error("追加 staged 材料至少需要一项输入");
    }

    clearLongPasteSuppression();
    materialFeedback.show({ kind: "progress", text: `正在检查 ${items.length} 项…` }, false);
    try {
      const result = await runtime.addStagedMaterials(items);
      if (result.feedback) {
        materialFeedback.show(result.feedback);
      } else {
        materialFeedback.clear();
      }
      return result;
    } catch (error) {
      materialFeedback.show({ kind: "warning", text: "材料添加失败，请稍后重试。" });
      throw error;
    }
  }

  async function handlePasteText(text: string): Promise<"inline" | "material"> {
    const disposition = await classifyComposerPaste(
      chatBridge?.runtime.controlGateway.httpBaseUrl ?? "",
      text
    );
    if (disposition === "inline") {
      return "inline";
    }
    const attachment = normalizeCapturedMaterial(await chatBridge?.createComposerTextMaterial?.(text));
    if (!attachment?.managed_asset_id) {
      throw new Error("长文本材料创建失败");
    }
    const guard = longPasteBroadcastGuardRef.current;
    guard.inFlight = true;
    guard.sawSuccessDuringFlight = false;
    guard.suppressedText = null;
    let result: StagedMaterialMutationResult;
    try {
      result = await addStagedMaterials([attachment]);
    } finally {
      guard.inFlight = false;
    }
    if (!hasStagedManagedAsset(result.materialContext, attachment.managed_asset_id)) {
      throw new Error("长文本材料未进入 Backend 权威快照");
    }
    if (!guard.sawSuccessDuringFlight && result.feedback?.kind === "success") {
      clearLongPasteSuppression();
      guard.suppressedText = result.feedback.text;
      guard.expireTimerId = window.setTimeout(() => {
        guard.expireTimerId = null;
        guard.suppressedText = null;
      }, 1500);
    }
    materialFeedback.show({
      kind: "success",
      text: `粘贴文本较长，已自动转为本轮材料「${attachment.display_name}」`
    });
    return "material";
  }

  async function handlePasteFiles(files: File[]): Promise<boolean> {
    const items = materialItemsFromFiles(
      files,
      file => chatBridge?.getPathForFile?.(file) ?? ""
    );
    if (items.length === 0) {
      return false;
    }
    await addStagedMaterials(items);
    return true;
  }

  async function handlePasteImage(): Promise<"material" | "empty"> {
    const rawAttachment = await chatBridge?.captureClipboardImageMaterial?.();
    // 剪贴板本身没有图片时不误报失败，避免粘贴空内容或非图文对象时弹出红色错误。
    if (rawAttachment === null || rawAttachment === undefined) {
      return "empty";
    }
    const attachment = normalizeCapturedMaterial(rawAttachment);
    if (!attachment?.managed_asset_id) {
      throw new Error("剪贴板图片材料创建失败");
    }
    const result = await addStagedMaterials([attachment]);
    if (!hasStagedManagedAsset(result.materialContext, attachment.managed_asset_id)) {
      throw new Error("剪贴板图片未进入 Backend 权威快照");
    }
    return "material";
  }

  async function handleSelectFiles(files: File[]): Promise<void> {
    const items = materialItemsFromFiles(
      files,
      file => chatBridge?.getPathForFile?.(file) ?? ""
    );
    if (items.length === 0) {
      materialFeedback.show({ kind: "warning", text: "没有拿到文件路径，请重新选择本地文件。" });
      return;
    }
    await addStagedMaterials(items);
  }

  function dismissFailureReport(): void {
    setDismissedFailureReport(materialFailureReport);
    void chatBridge?.clearMaterialFailureReport?.().catch(error => {
      chatBridge.reportDiagnostic?.("warn", "materials.failure_report_clear_failed", error);
    });
  }

  const dropZoneHandlers = {
    onDragOver(event: DragEvent<HTMLElement>) {
      event.preventDefault();
      setIsDragActive(true);
    },
    onDragLeave(event: DragEvent<HTMLElement>) {
      if (event.currentTarget === event.target) {
        setIsDragActive(false);
      }
    },
    onDrop(event: DragEvent<HTMLElement>) {
      event.preventDefault();
      setIsDragActive(false);
      const items = materialItemsFromFiles(event.dataTransfer.files, file => chatBridge?.getPathForFile?.(file) ?? "");
      if (items.length > 0) {
        void addStagedMaterials(items)
          .catch(() => {
            return;
          });
        return;
      }

      materialFeedback.show({ kind: "warning", text: "没有拿到文件路径，请从资源管理器拖入本地文件或文件夹。" });
    }
  };

  const visibleFailureReport = materialFailureReport && materialFailureReport !== dismissedFailureReport
    ? materialFailureReport
    : null;
  const hasStagedMaterials = (runtime.materialContext?.turn_material_context.staged_materials.length ?? 0) > 0;
  const holdSuggestions = runtime.voiceState !== "ready" || !!runtime.liveTranscript || pendingInteractionsByActivityId.size > 0;
  const showAdjustment = chatMode === "expanded" && !holdSuggestions && !!runtime.workspace.reminderSnapshot.adjustment;

  return (
    <ChatDockShell
      mode={chatMode}
    >
      <main
        className="chat-shell"
        data-mode="expanded"
        data-window="chat"
        {...dropZoneHandlers}
      >
        <ChatResizeHandles bridge={chatBridge} />
        {isDragActive ? <div className="chat-drop-overlay">松开以添加到本轮材料</div> : null}
        <header className="chat-titlebar">
          <div className="chat-title-drag-region" {...collapseGesture}>
            <span className="chat-brand">NearMate</span>
            <span className="chat-title-divider" aria-hidden="true" />
            <img className="chat-title-avatar" src={companionAvatarUrl} alt="" />
            <div className="chat-title-identity">
              <strong>{runtime.state.companionName}</strong>
              <span>你的桌面陪伴</span>
            </div>
            <span
              className={`chat-title-status chat-title-status--${companionStatus.state}`}
              data-voice-state={companionStatus.state}
              role="status"
            >
              <span className="chat-title-status-dot" aria-hidden="true" />
              {companionStatus.label}
            </span>
            {companionStatus.wakeMode !== "unknown" && companionStatus.state !== "waiting_wake" && companionStatus.state !== "available" ? (
              <span className="chat-title-wake-mode">{companionStatus.wakeLabel}</span>
            ) : null}
          </div>
          <div className="chat-title-tagline" aria-label="陪伴寄语">
            <span>有我在，一切都会更好</span>
            <span aria-hidden="true">♡</span>
          </div>
          <div className="chat-window-actions">
            <button
              type="button"
              aria-label="收起聊天窗口"
              title="收起聊天窗口（对话与草稿会保留）"
              onClick={collapseChat}
            >
              <span className="chat-minimize-icon" aria-hidden="true" />
            </button>
          </div>
        </header>
        <div className="chat-layout">
          <section className="chat-main-column">
            <section className="chat-history-surface" aria-label="聊天记录">
              <ChatMessageList
                state={runtime.state}
                companionAvatarUrl={companionAvatarUrl}
                userAvatarUrl={userAvatarUrl}
                isThinking={runtime.voiceState === "thinking"}
                highlightedInteractionId={highlightedInteractionId}
                scrollToBottomSignal={scrollToBottomSignal}
                initialScrollState={scrollStateRef.current}
                onScrollStateChange={handleScrollStateChange}
                interactionDrafts={interactionDrafts}
                onInteractionDraftChange={handleInteractionDraftChange}
                onAnswerInteraction={runtime.submitWorkInteractionAction}
                onEditTurnSubmission={runtime.editTurnSubmission}
                onDeleteTurnSubmission={runtime.deleteTurnSubmission}
                onResumeTurnSubmission={runtime.resumeTurnSubmission}
                onRetryTurnSubmission={runtime.retryTurnSubmission}
                onOpenOutputPath={openPathInFolder}
              />
              {showAdjustment && chatBridge?.runtime?.controlGateway?.httpBaseUrl ? (
                <ReminderAdjustmentCard
                  baseUrl={chatBridge.runtime.controlGateway.httpBaseUrl}
                  snapshot={runtime.workspace.reminderSnapshot}
                />
              ) : null}
              {chatBridge?.runtime?.controlGateway?.httpBaseUrl ? (
                <MemorySuggestion
                  baseUrl={chatBridge.runtime.controlGateway.httpBaseUrl}
                  refreshKey={runtime.state.companionName + "/" + (runtime.state.messages.at(-1)?.id ?? "")}
                  quiet={holdSuggestions || showAdjustment}
                  allowCare={
                    chatModeHydrated && chatMode==="expanded" && !composerDraft && !assistantOutputError &&
                    !hasStagedMaterials && !isDragActive && !visibleFailureReport && !runtime.textSubmitError &&
                    runtime.workspace.activitySnapshot.active.length===0 &&
                    !runtime.workspace.reminderSnapshot.active.some(item=>item.state==="ringing") &&
                    runtime.state.messages.some(message=>message.role==="user" && (!message.kind || message.kind==="text"))
                  }
                  onChat={draftCheckIn}
                />
              ) : null}
              <MaterialShelf
                pool={runtime.materialContext}
                removeMaterialItem={runtime.removeMaterialItem}
                getMaterialThumbnail={chatBridge?.getMaterialThumbnail}
                onMaterialRemoved={materialFeedback.clear}
              />
              <RecentMaterialShelf
                materials={runtime.materialContext?.recent_materials ?? []}
                refresh={runtime.refreshMaterialContext}
                forget={runtime.forgetRecentMaterial}
                onOpenPath={chatBridge?.showItemInFolder ? openPathInFolder : undefined}
              />
              {visibleFailureReport ? (
                <MaterialFailureReportCard
                  report={visibleFailureReport}
                  onDismiss={dismissFailureReport}
                />
              ) : null}
              {runtime.materialMutationError ? (
                <div className="chat-material-feedback" data-kind="warning" role="status">
                  <span>{runtime.materialMutationError}</span>
                  {runtime.clearMaterialMutationError ? (
                    <button
                      type="button"
                      className="chat-material-feedback-dismiss"
                      aria-label="关闭材料错误提示"
                      title="关闭"
                      onClick={runtime.clearMaterialMutationError}
                    >
                      <X size={13} aria-hidden="true" />
                    </button>
                  ) : null}
                </div>
              ) : null}
              {materialFeedback.feedback ? (
                <div
                  className="chat-material-feedback"
                  data-kind={materialFeedback.feedback.kind}
                  role="status"
                >
                  <span>{materialFeedback.feedback.text}</span>
                  {materialFeedback.feedback.kind !== "progress" ? (
                    <button
                      type="button"
                      className="chat-material-feedback-dismiss"
                      aria-label="关闭材料提示"
                      title="关闭"
                      onClick={materialFeedback.clear}
                    >
                      <X size={13} aria-hidden="true" />
                    </button>
                  ) : null}
                </div>
              ) : null}
            </section>
            {runtime.liveTranscript ? (
              <div className="chat-live-transcript" role="status" aria-live="polite">
                <span>实时转写</span>
                <p>{runtime.liveTranscript}</p>
              </div>
            ) : null}
            <section className="chat-composer-surface" aria-label="聊天输入区">
              <ChatComposer
                errorMessage={assistantOutputError ?? runtime.textSubmitError}
                isSubmissionDisabled={assistantOutputError !== null}
                hasStagedMaterials={hasStagedMaterials}
                draft={composerDraft}
                onDraftChange={setComposerDraft}
                onPasteText={handlePasteText}
                onPasteImage={handlePasteImage}
                onPasteFiles={handlePasteFiles}
                onSelectFiles={handleSelectFiles}
                onFocus={() => {
                  void chatBridge?.prepareEnvironmentSnapshot?.().catch(error => {
                    chatBridge?.reportDiagnostic?.("warn", "environment.prepare_failed", error);
                  });
                }}
                onSubmit={async ({ messageText }) => {
                  materialFeedback.clear();
                  setScrollToBottomSignal(current => current + 1);
                  await runtime.submitText(messageText);
                }}
              />
            </section>
          </section>
          <ChatStatusRail
            companionName={runtime.state.companionName}
            voiceState={runtime.voiceState}
            companionStatus={companionStatus}
            workspace={runtime.workspace}
            llmAccountStatus={runtime.workspace.llmAccountStatus}
            pendingInteractionsByActivityId={pendingInteractionsByActivityId}
            onFocusInteraction={requestId => setInteractionFocusRequestId(requestId)}
          />
        </div>
      </main>
    </ChatDockShell>
  );
}
