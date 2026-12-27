import { Fragment, memo, type ReactNode, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, Check, Copy, FolderOpen } from "lucide-react";
import { createDraftAssistantMessage, type ChatMessage, type ChatState } from "./chatReducer";
import { LinkifiedText } from "../components/LinkifiedText";
import {
  BackgroundAgentInteractionCard,
  type InteractionQuestionDraft
} from "./BackgroundAgentInteractionCard";
import type { BackgroundAgentInteractionAction } from "./backgroundAgentInteractionClient";
import { TurnSubmissionMessage } from "./TurnSubmissionMessage";

const TIME_DIVIDER_GAP = 10 * 60 * 1000;
const TASK_RESULT_COLLAPSE_CHAR_THRESHOLD = 420;
const TASK_RESULT_COLLAPSE_LINE_THRESHOLD = 10;

const TASK_RESULT_STATUS_LABELS: Record<"completed" | "failed" | "cancelled", string> = {
  completed: "已完成",
  failed: "执行失败",
  cancelled: "已取消"
};

export type ChatScrollState = {
  scrollTop: number;
  isAtBottom: boolean;
  unreadCount?: number;
  seenMessageCount?: number;
};

export type ChatMessageListProps = {
  state: ChatState;
  companionAvatarUrl: string;
  userAvatarUrl: string;
  searchQuery?: string;
  currentMatchId?: string | null;
  welcome?: ReactNode;
  isThinking?: boolean;
  highlightedInteractionId?: string | null;
  scrollToBottomSignal?: number;
  initialScrollState?: ChatScrollState | null;
  onScrollStateChange?(next: ChatScrollState): void;
  interactionDrafts?: Record<string, InteractionQuestionDraft>;
  onInteractionDraftChange?(requestId: string, draft: InteractionQuestionDraft): void;
  onAnswerInteraction?(answer: BackgroundAgentInteractionAction): Promise<void>;
  onOpenOutputPath?(path: string): Promise<void>;
  onEditTurnSubmission?(submissionId: string, messageText: string): Promise<void>;
  onDeleteTurnSubmission?(submissionId: string): Promise<void>;
  onResumeTurnSubmission?(submissionId: string): Promise<void>;
  onRetryTurnSubmission?(submissionId: string): Promise<void>;
};

/**
 * ChatMessageList 渲染聊天消息滚动区。
 * 核心入参是聊天状态与两侧头像 URL；输出左右分列的消息气泡和空态。
 */
export function ChatMessageList({
  state,
  companionAvatarUrl,
  userAvatarUrl,
  searchQuery = "",
  currentMatchId = null,
  welcome,
  isThinking = false,
  highlightedInteractionId = null,
  scrollToBottomSignal = 0,
  initialScrollState = null,
  onScrollStateChange,
  interactionDrafts,
  onInteractionDraftChange,
  onAnswerInteraction,
  onOpenOutputPath,
  onEditTurnSubmission,
  onDeleteTurnSubmission,
  onResumeTurnSubmission,
  onRetryTurnSubmission
}: ChatMessageListProps) {
  const messageListRef = useRef<HTMLElement | null>(null);
  const seenBeforeCollapse = initialScrollState?.seenMessageCount ?? state.messages.length;
  const userSpokeWhileCollapsed = initialScrollState !== null
    && !initialScrollState.isAtBottom
    && state.messages.slice(seenBeforeCollapse).some(message => message.role === "user");
  const initialAtBottom = userSpokeWhileCollapsed ? true : (initialScrollState?.isAtBottom ?? true);
  const initialUnreadCount = initialAtBottom
    ? 0
    : (initialScrollState?.unreadCount ?? 0) + Math.max(0, state.messages.length - seenBeforeCollapse);
  // 用户往上翻历史时不能被流式回复强行拉回底部。只在用户仍停在底部时跟随新内容。
  const shouldFollowTailRef = useRef(initialAtBottom);
  const [isAtBottom, setIsAtBottom] = useState(initialAtBottom);
  const [unreadCount, setUnreadCount] = useState(initialUnreadCount);
  const unreadCountRef = useRef(initialUnreadCount);
  const visibleMessages = useMemo(() => {
    const draftMessage = createDraftAssistantMessage(state);
    return draftMessage ? [...state.messages, draftMessage] : state.messages;
  }, [state]);
  const { inFlightSubmissionTexts, finalizedUserTexts } = useMemo(() => {
    const inFlight = new Set<string>();
    const finalized = new Set<string>();
    for (const message of state.messages) {
      if (message.role !== "user") {
        continue;
      }
      const trimmed = message.text.trim();
      if (!trimmed) {
        continue;
      }
      if (message.submissionId) {
        if (message.submissionState !== "failed") {
          inFlight.add(trimmed);
        }
      } else {
        finalized.add(trimmed);
      }
    }
    return { inFlightSubmissionTexts: inFlight, finalizedUserTexts: finalized };
  }, [state.messages]);
  const showThinkingBubble = isThinking && !state.draftAssistantText.trim();
  const previousMessageCountRef = useRef(state.messages.length);
  const previousSignalRef = useRef(scrollToBottomSignal);

  function updateUnreadCount(nextCount: number): void {
    unreadCountRef.current = nextCount;
    setUnreadCount(nextCount);
  }

  useLayoutEffect(() => {
    const messageList = messageListRef.current;
    if (!messageList || !initialScrollState) {
      return;
    }
    if (initialAtBottom) {
      messageList.scrollTop = messageList.scrollHeight;
      return;
    }
    messageList.scrollTop = initialScrollState.scrollTop;
    // 只在组件首次挂载时恢复之前的滚动锚点。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useLayoutEffect(() => {
    const list = messageListRef.current;
    if (!list || typeof ResizeObserver === "undefined") return;
    // 详情栏改变行宽、输入框或提醒占用高度时，消息本身不会变化。
    const observer = new ResizeObserver(() => {
      if (shouldFollowTailRef.current) list.scrollTop = list.scrollHeight;
    });
    observer.observe(list);
    return () => observer.disconnect();
  }, []);

  useLayoutEffect(() => {
    const list = messageListRef.current;
    if (!currentMatchId || !list) return;
    const current = list.querySelector<HTMLElement>('article[aria-current="true"]');
    if (!current) return;
    const target = current.querySelector("mark") ?? current;
    const viewport = list.getBoundingClientRect();
    const item = target.getBoundingClientRect();
    list.scrollTop += item.top - viewport.top - (viewport.height - item.height) / 2;
    shouldFollowTailRef.current = list.scrollHeight - list.scrollTop - list.clientHeight <= 24;
  }, [currentMatchId, searchQuery]);

  useEffect(() => {
    /**
     * 聊天窗口只允许消息列表滚动，避免 scrollIntoView 把外层页面推到输入框下方。
     * 本人新发消息主动回底；用户停在历史区时记录未读数并由浮动按钮引导回底。
     */
    const messageList = messageListRef.current;
    const messageDelta = state.messages.length - previousMessageCountRef.current;
    previousMessageCountRef.current = state.messages.length;
    const signalChanged = scrollToBottomSignal !== previousSignalRef.current;
    previousSignalRef.current = scrollToBottomSignal;
    const lastStableMessage = state.messages[state.messages.length - 1];
    const userInitiatedNewMessage = signalChanged
      || (messageDelta > 0 && lastStableMessage?.role === "user");

    if (userInitiatedNewMessage) {
      shouldFollowTailRef.current = true;
      setIsAtBottom(true);
      updateUnreadCount(0);
    }

    if (!messageList) {
      return;
    }

    if (shouldFollowTailRef.current) {
      messageList.scrollTop = messageList.scrollHeight;
      onScrollStateChange?.({
        scrollTop: messageList.scrollTop,
        isAtBottom: true,
        unreadCount: 0,
        seenMessageCount: state.messages.length
      });
      return;
    }

    if (messageDelta > 0) {
      const nextUnread = unreadCountRef.current + messageDelta;
      updateUnreadCount(nextUnread);
      onScrollStateChange?.({
        scrollTop: messageList.scrollTop,
        isAtBottom: false,
        unreadCount: nextUnread,
        seenMessageCount: state.messages.length
      });
    }
  }, [
    visibleMessages.length,
    state.messages,
    state.draftAssistantText,
    showThinkingBubble,
    scrollToBottomSignal,
    onScrollStateChange
  ]);

  function jumpToBottom(): void {
    const messageList = messageListRef.current;
    shouldFollowTailRef.current = true;
    setIsAtBottom(true);
    updateUnreadCount(0);
    if (!messageList) {
      return;
    }
    // 直接瞬时定位到底部：避免 smooth 平滑滚动首帧触发 onScroll 时因仍距底 >24px 把 shouldFollowTailRef 重新打回 false。
    messageList.scrollTop = messageList.scrollHeight;
    onScrollStateChange?.({
      scrollTop: messageList.scrollTop,
      isAtBottom: true,
      unreadCount: 0,
      seenMessageCount: state.messages.length
    });
  }

  return (
    <div className="chat-message-list-wrap">
      <section
        ref={messageListRef}
        className="chat-message-list"
        aria-label="聊天记录"
        onScroll={event => {
          const messageList = event.currentTarget;
          // 留出 24px 误差，避免滚动条和小数像素让“在底部”反复抖动。
          const atBottom =
            messageList.scrollHeight - messageList.scrollTop - messageList.clientHeight <= 24;
          shouldFollowTailRef.current = atBottom;
          setIsAtBottom(atBottom);
          if (atBottom) {
            updateUnreadCount(0);
          }
          onScrollStateChange?.({
            scrollTop: messageList.scrollTop,
            isAtBottom: atBottom,
            unreadCount: atBottom ? 0 : unreadCountRef.current,
            seenMessageCount: state.messages.length
          });
        }}
      >
        {visibleMessages.length === 0 && !showThinkingBubble ? welcome : null}
        {visibleMessages.map((message, index) => (
          <Fragment key={message.id}>
            <MessageTimeDivider
              previous={visibleMessages[index - 1]?.createdAt}
              timestamp={message.createdAt}
            />
            <ChatMessageBubble
              isDraft={index >= state.messages.length}
              searchQuery={index < state.messages.length ? searchQuery : ""}
              currentMatch={message.id === currentMatchId}
              message={message}
              avatarUrl={message.role === "user" ? userAvatarUrl : companionAvatarUrl}
              highlightedInteractionId={highlightedInteractionId}
              interactionDrafts={interactionDrafts}
              inFlightSubmissionTexts={inFlightSubmissionTexts}
              finalizedUserTexts={finalizedUserTexts}
              onInteractionDraftChange={onInteractionDraftChange}
              onAnswerInteraction={onAnswerInteraction}
              onOpenOutputPath={onOpenOutputPath}
              onEditTurnSubmission={onEditTurnSubmission}
              onDeleteTurnSubmission={onDeleteTurnSubmission}
              onResumeTurnSubmission={onResumeTurnSubmission}
              onRetryTurnSubmission={onRetryTurnSubmission}
            />
          </Fragment>
        ))}

        {showThinkingBubble ? (
          <article
            className="chat-message chat-message--thinking"
            data-role="assistant"
            role="status"
            aria-live="polite"
          >
            <div className="chat-message-inner">
              <img className="chat-avatar" src={companionAvatarUrl} alt="" />
              <div className="chat-message-content">
                <div className="chat-sender-row">
                  <span className="chat-sender-name">{state.companionName}</span>
                </div>
                <p className="chat-bubble chat-thinking-bubble">
                  <span>正在思考</span>
                  <span className="chat-thinking-dots" aria-hidden="true">
                    <i /><i /><i />
                  </span>
                </p>
              </div>
            </div>
          </article>
        ) : null}
      </section>
      {!isAtBottom ? (
        <button
          type="button"
          className="chat-jump-to-bottom"
          title="回到底部"
          onClick={jumpToBottom}
        >
          <ArrowDown size={14} aria-hidden="true" />
          <span className="chat-visually-hidden">{unreadCount > 0 ? `回到底部（${unreadCount} 条新消息）` : "回到底部"}</span>
          {unreadCount > 0 && <span aria-hidden="true">{unreadCount > 99 ? "99+" : unreadCount}</span>}
        </button>
      ) : null}
    </div>
  );
}

const MessageTimeDivider = memo(function MessageTimeDivider({ previous, timestamp }: {
  previous?: number;
  timestamp: number;
}) {
  const newDay = previous === undefined || !sameLocalDay(previous, timestamp);
  if (!newDay && timestamp - previous < TIME_DIVIDER_GAP) return null;
  return (
    <div className="chat-date-divider">
      {newDay && <span aria-label="消息日期">{formatDateDivider(timestamp)}</span>}
      <time aria-label="对话时间">{formatMessageTime(timestamp)}</time>
    </div>
  );
});

type ChatMessageBubbleProps = {
  isDraft: boolean;
  searchQuery: string;
  currentMatch: boolean;
  message: ChatMessage;
  avatarUrl: string;
  highlightedInteractionId?: string | null;
  interactionDrafts?: Record<string, InteractionQuestionDraft>;
  inFlightSubmissionTexts?: ReadonlySet<string>;
  finalizedUserTexts?: ReadonlySet<string>;
  onInteractionDraftChange?: ChatMessageListProps["onInteractionDraftChange"];
  onAnswerInteraction?: ChatMessageListProps["onAnswerInteraction"];
  onOpenOutputPath?: ChatMessageListProps["onOpenOutputPath"];
  onEditTurnSubmission?: ChatMessageListProps["onEditTurnSubmission"];
  onDeleteTurnSubmission?: ChatMessageListProps["onDeleteTurnSubmission"];
  onResumeTurnSubmission?: ChatMessageListProps["onResumeTurnSubmission"];
  onRetryTurnSubmission?: ChatMessageListProps["onRetryTurnSubmission"];
};

/**
 * ChatMessageBubble 渲染单条聊天消息。
 * 核心入参是消息对象和头像 URL；输出符合 QQ 类左右布局的头像、名字和气泡。
 */
const ChatMessageBubble = memo(function ChatMessageBubble({
  isDraft,
  searchQuery,
  currentMatch,
  message,
  avatarUrl,
  highlightedInteractionId,
  interactionDrafts,
  inFlightSubmissionTexts,
  finalizedUserTexts,
  onInteractionDraftChange,
  onAnswerInteraction,
  onOpenOutputPath,
  onEditTurnSubmission,
  onDeleteTurnSubmission,
  onResumeTurnSubmission,
  onRetryTurnSubmission
}: ChatMessageBubbleProps) {
  return (
    <article className="chat-message" data-role={message.role} aria-current={currentMatch || undefined}>
      <div className="chat-message-inner">
        <img className="chat-avatar" src={avatarUrl} alt="" />
        <div className="chat-message-content">
          <div className="chat-sender-row">
            <span className="chat-sender-name">{message.senderName}</span>
            <time>{formatMessageTime(message.createdAt)}</time>
          </div>
          {message.kind === "task_result" && message.taskResult ? (
            <ChatTaskResultCard
              taskResult={message.taskResult}
              searchQuery={searchQuery}
              currentMatch={currentMatch}
              onOpenOutputPath={onOpenOutputPath}
            />
          ) : message.kind === "agent_interaction" && message.agentInteraction ? (
            <BackgroundAgentInteractionCard
              interaction={message.agentInteraction}
              highlighted={highlightedInteractionId === message.agentInteraction.requestId}
              questionDraft={interactionDrafts?.[message.agentInteraction.requestId]}
              inFlightSubmissionTexts={inFlightSubmissionTexts}
              finalizedUserTexts={finalizedUserTexts}
              onQuestionDraftChange={onInteractionDraftChange}
              onAnswer={answer => {
                if (!onAnswerInteraction) {
                  return Promise.reject(new Error("后台交互回答端口不可用"));
                }
                return onAnswerInteraction(answer);
              }}
            />
          ) : message.role === "user" && message.submissionId && message.submissionState ? (
            <TurnSubmissionMessage
              message={message}
              onEdit={onEditTurnSubmission}
              onDelete={onDeleteTurnSubmission}
              onResume={onResumeTurnSubmission}
              onRetry={onRetryTurnSubmission}
            />
          ) : (
            <>
              <div className="chat-text-row">
                <p className="chat-bubble">
                  <LinkifiedText text={message.text} highlight={searchQuery} />
                </p>
                {!isDraft && message.text && <ChatCopyButton text={message.text} />}
              </div>
              {message.references?.map(reference => (
                <details className="chat-reference-card" key={`${reference.displayName}-${reference.text}`}>
                  <summary>{reference.displayName}</summary>
                  <p>{reference.text}</p>
                </details>
              ))}
            </>
          )}
        </div>
      </div>
    </article>
  );
});

function ChatCopyButton({ text, label }: { text: string; label?: string }) {
  const [feedback, setFeedback] = useState<"copied" | "failed" | null>(null);
  useEffect(() => {
    if (!feedback) return;
    const timer = window.setTimeout(() => setFeedback(null), 1800);
    return () => window.clearTimeout(timer);
  }, [feedback]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setFeedback("copied");
    } catch {
      setFeedback("failed");
    }
  }

  const title = feedback === "copied" ? "已复制" : feedback === "failed" ? "复制失败" : label ?? "复制消息";
  return (
    <span className={label ? "chat-task-copy" : "chat-message-copy"} data-feedback={feedback}>
      {feedback && <span className="chat-task-result-copy-status" data-state={feedback} role="status">{title}</span>}
      <button
        type="button"
        className={label ? "chat-task-result-icon-button" : "chat-copy-button"}
        aria-label={title}
        title={title}
        onClick={() => void copy()}
      >
        {feedback === "copied" ? <Check size={15} aria-hidden="true" /> : <Copy size={15} aria-hidden="true" />}
      </button>
    </span>
  );
}

type ChatTaskResultCardProps = {
  searchQuery: string;
  currentMatch: boolean;
  taskResult: NonNullable<ChatMessage["taskResult"]>;
  onOpenOutputPath?: ChatMessageListProps["onOpenOutputPath"];
};

type OutputPathFeedback = {
  kind: "copied" | "failed";
  text: string;
};

/**
 * ChatTaskResultCard 渲染聊天窗口里的文本产物结果卡。
 * 核心入参是 taskResult 消息数据；输出可阅读、可复制、可追溯来源的卡片。
 */
function ChatTaskResultCard({ taskResult, searchQuery, currentMatch, onOpenOutputPath }: ChatTaskResultCardProps) {
  const [isBodyExpanded, setIsBodyExpanded] = useState(false);
  const showFullBody = isBodyExpanded || currentMatch;
  const [pathFeedback, setPathFeedback] = useState<Record<string, OutputPathFeedback>>({});
  const pathFeedbackTimersRef = useRef<Map<string, number>>(new Map());

  useEffect(() => () => {
    for (const timer of pathFeedbackTimersRef.current.values()) {
      window.clearTimeout(timer);
    }
    pathFeedbackTimersRef.current.clear();
  }, []);

  function setTransientPathFeedback(path: string, feedback: OutputPathFeedback): void {
    const existingTimer = pathFeedbackTimersRef.current.get(path);
    if (existingTimer !== undefined) {
      window.clearTimeout(existingTimer);
    }
    setPathFeedback(current => ({ ...current, [path]: feedback }));
    const timer = window.setTimeout(() => {
      pathFeedbackTimersRef.current.delete(path);
      setPathFeedback(current => {
        if (current[path] !== feedback) {
          return current;
        }
        const next = { ...current };
        delete next[path];
        return next;
      });
    }, 2400);
    pathFeedbackTimersRef.current.set(path, timer);
  }

  async function copyOutputPath(path: string): Promise<void> {
    try {
      if (!navigator.clipboard?.writeText) {
        throw new Error("clipboard_unavailable");
      }
      await navigator.clipboard.writeText(path);
      setTransientPathFeedback(path, { kind: "copied", text: "路径已复制" });
    } catch {
      setTransientPathFeedback(path, { kind: "failed", text: "复制路径失败" });
    }
  }

  async function openOutputPath(path: string): Promise<void> {
    try {
      if (!onOpenOutputPath) {
        throw new Error("open_output_unavailable");
      }
      await onOpenOutputPath(path);
    } catch {
      setTransientPathFeedback(path, { kind: "failed", text: "无法打开所在文件夹，文件可能已移动或删除" });
    }
  }

  const isLongBody = taskResult.contentText.length > TASK_RESULT_COLLAPSE_CHAR_THRESHOLD
    || taskResult.contentText.split("\n").length > TASK_RESULT_COLLAPSE_LINE_THRESHOLD;

  return (
    <section className="chat-task-result-card" data-status={taskResult.status}>
      <div className="chat-task-result-header">
        <div className="chat-task-result-heading">
          <span className="chat-task-result-badge" data-status={taskResult.status}>
            {TASK_RESULT_STATUS_LABELS[taskResult.status]}
          </span>
          <h3><LinkifiedText text={taskResult.goal} highlight={searchQuery} /></h3>
        </div>
        <div className="chat-task-result-header-actions">
          <ChatCopyButton
            text={taskResult.contentText}
            label={taskResult.status === "completed" ? "复制结果" : "复制详情"}
          />
        </div>
      </div>
      <div className={isLongBody && !showFullBody ? "chat-task-result-body-wrap is-clamped" : "chat-task-result-body-wrap"}>
        <p className="chat-task-result-body"><LinkifiedText text={taskResult.contentText} highlight={searchQuery} /></p>
      </div>
      {isLongBody && !currentMatch ? (
        <button
          type="button"
          className="chat-task-result-expand-toggle"
          aria-expanded={isBodyExpanded}
          onClick={() => setIsBodyExpanded(current => !current)}
        >
          {isBodyExpanded ? "收起内容" : "展开全部"}
        </button>
      ) : null}
      {taskResult.sourceMaterials.length > 0 ? (
        <div className="chat-task-result-sources" aria-label="来源材料">
          {taskResult.sourceMaterials.map(source => (
            <span key={source}>{source}</span>
          ))}
        </div>
      ) : null}
      {taskResult.outputPaths.length > 0 ? (
        <div className="chat-task-result-outputs" aria-label="交付文件">
          {taskResult.outputPaths.map(path => {
            const feedback = pathFeedback[path];
            return (
              <div key={path} className="chat-task-result-output-item">
                <div className="chat-task-result-output-row">
                  <span title={path}>{displayPathName(path)}</span>
                  <div className="chat-task-result-output-actions">
                    <button
                      type="button"
                      className="chat-task-result-icon-button"
                      aria-label={`复制 ${displayPathName(path)} 路径`}
                      title="复制路径"
                      onClick={() => void copyOutputPath(path)}
                    >
                      {feedback?.kind === "copied"
                        ? <Check size={14} aria-hidden="true" />
                        : <Copy size={14} aria-hidden="true" />}
                    </button>
                    <button
                      type="button"
                      className="chat-task-result-icon-button"
                      aria-label={`打开 ${displayPathName(path)} 所在文件夹`}
                      title="打开所在文件夹"
                      onClick={() => void openOutputPath(path)}
                    >
                      <FolderOpen size={15} aria-hidden="true" />
                    </button>
                  </div>
                </div>
                {feedback ? (
                  <small
                    className="chat-task-result-output-feedback"
                    data-kind={feedback.kind}
                    role="status"
                  >
                    {feedback.text}
                  </small>
                ) : null}
              </div>
            );
          })}
        </div>
      ) : null}
    </section>
  );
}

/**
 * 从绝对路径提取适合结果卡展示的文件名。
 *
 * @param path Backend 校验过的交付文件绝对路径。
 * @returns 文件名；路径无法拆分时返回原字符串。
 */
function displayPathName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).at(-1) ?? path;
}

const messageClock = new Intl.DateTimeFormat("zh-CN", {
  hour: "2-digit",
  minute: "2-digit",
  hour12: false
});

function formatMessageTime(timestamp: number): string {
  return messageClock.format(timestamp);
}

function sameLocalDay(first: number, second: number) {
  return new Date(first).toDateString() === new Date(second).toDateString();
}

/**
 * 为当前消息段落提供一个轻量日期分隔线，让滚动中的消息有清晰的时间锚点。
 *
 * @param timestamp 消息创建时间的毫秒时间戳。
 * @returns 今天、昨天或本地化短日期。
 */
function formatDateDivider(timestamp: number): string {
  const messageDate = new Date(timestamp);
  const now = new Date();
  if (sameLocalDay(timestamp, now.getTime())) {
    return "今天";
  }

  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (sameLocalDay(timestamp, yesterday.getTime())) {
    return "昨天";
  }

  return new Intl.DateTimeFormat("zh-CN", {
    year: messageDate.getFullYear() !== now.getFullYear() ? "numeric" : undefined,
    month: "long",
    day: "numeric"
  }).format(messageDate);
}
