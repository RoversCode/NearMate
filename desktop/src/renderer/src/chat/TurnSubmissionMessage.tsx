import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import {
  Check,
  CircleAlert,
  Clock3,
  LoaderCircle,
  Pause,
  Pencil,
  Play,
  RotateCcw,
  Trash2,
  X
} from "lucide-react";
import { LinkifiedText } from "../components/LinkifiedText";
import type { ChatMessage } from "./chatReducer";
import { useInlineConfirm } from "./useInlineConfirm";

type TurnSubmissionMessageProps = {
  message: ChatMessage;
  onEdit?(submissionId: string, messageText: string): Promise<void>;
  onDelete?(submissionId: string): Promise<void>;
  onResume?(submissionId: string): Promise<void>;
  onRetry?(submissionId: string): Promise<void>;
};

type SubmissionOperation = "edit" | "delete" | "resume" | "retry";

const SUBMISSION_STATUS_LABELS = {
  preparing: "正在准备",
  queued: "等待发送",
  paused: "语音输入优先，已暂停",
  failed: "发送准备失败",
  awaiting_final: "正在确认发送"
} as const;

const ACTIVE_OPERATION_LABELS: Record<SubmissionOperation, string> = {
  edit: "正在保存修改…",
  delete: "正在删除…",
  resume: "正在恢复发送…",
  retry: "正在重试发送…"
};

/**
 * 渲染一条尚未正式派发的用户文本。
 *
 * Args:
 *   props: 待发消息及 Backend 队列命令回调。
 *
 * Returns:
 *   带状态、原位编辑和恢复操作的用户气泡。
 */
export function TurnSubmissionMessage({
  message,
  onEdit,
  onDelete,
  onResume,
  onRetry
}: TurnSubmissionMessageProps) {
  const [isEditing, setIsEditing] = useState(false);
  const [editingText, setEditingText] = useState(message.text);
  const [activeOperation, setActiveOperation] = useState<SubmissionOperation | null>(null);
  const [operationError, setOperationError] = useState<string | null>(null);
  const operationInFlightRef = useRef(false);
  const editorRef = useRef<HTMLTextAreaElement | null>(null);
  const deleteConfirm = useInlineConfirm();
  const isDeleteArmed = deleteConfirm.isArmed();
  const isAcknowledged = message.submissionAcknowledged === true;
  const trimmedEditingText = editingText.trim();
  const submissionId = message.submissionId;
  const submissionState = message.submissionState;

  useEffect(() => {
    if (!isEditing) {
      setEditingText(message.text);
      return;
    }
    const textarea = editorRef.current;
    if (textarea) {
      textarea.focus();
      const length = textarea.value.length;
      textarea.setSelectionRange(length, length);
    }
  }, [isEditing, message.text]);

  /**
   * 执行单条队列命令，并把瞬时失败留在当前气泡内。
   *
   * Args:
   *   operation: 当前操作类型，用于锁定对应按钮和编辑状态。
   *   callback: 调用 Backend 队列命令的异步函数。
   *
   * Returns:
   *   命令结束且本地操作状态完成收口后的 Promise。
   */
  async function runOperation(
    operation: SubmissionOperation,
    callback: (() => Promise<void>) | undefined
  ): Promise<void> {
    if (!callback || operationInFlightRef.current || activeOperation !== null) {
      return;
    }
    operationInFlightRef.current = true;
    setActiveOperation(operation);
    setOperationError(null);
    try {
      await callback();
      if (operation === "edit") {
        setIsEditing(false);
      }
    } catch {
      setOperationError("操作失败，请重试。");
    } finally {
      operationInFlightRef.current = false;
      setActiveOperation(null);
    }
  }

  if (!submissionId || !submissionState) {
    return null;
  }
  const activeSubmissionId = submissionId;

  function cancelEdit(): void {
    setEditingText(message.text);
    setIsEditing(false);
    setOperationError(null);
  }

  function saveEdit(): void {
    if (!trimmedEditingText || activeOperation !== null) {
      return;
    }
    if (trimmedEditingText === message.text) {
      setIsEditing(false);
      setOperationError(null);
      return;
    }
    void runOperation(
      "edit",
      onEdit ? () => onEdit(activeSubmissionId, trimmedEditingText) : undefined
    );
  }

  function handleEditorKeyDown(event: KeyboardEvent<HTMLTextAreaElement>): void {
    if (event.nativeEvent.isComposing || event.keyCode === 229) {
      return;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      cancelEdit();
      return;
    }
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      saveEdit();
    }
  }

  const StatusIcon = activeOperation !== null
    ? LoaderCircle
    : submissionState === "failed"
      ? CircleAlert
      : submissionState === "paused"
        ? Pause
        : Clock3;
  const statusText = activeOperation !== null
    ? ACTIVE_OPERATION_LABELS[activeOperation]
    : submissionState === "failed" && message.submissionError
      ? message.submissionError
      : SUBMISSION_STATUS_LABELS[submissionState];

  return (
    <div className="chat-turn-submission" data-state={submissionState}>
      {isEditing ? (
        <div className="chat-turn-submission-editor">
          <textarea
            ref={editorRef}
            aria-label="编辑待发文本"
            value={editingText}
            disabled={activeOperation !== null}
            rows={2}
            onChange={event => setEditingText(event.currentTarget.value)}
            onKeyDown={handleEditorKeyDown}
          />
          <div className="chat-turn-submission-editor-actions">
            <span className="chat-turn-submission-editor-hint">
              {navigator.platform.startsWith("Mac") ? "⌘Enter" : "Ctrl+Enter"} 保存 · Esc 取消
            </span>
            <IconButton
              label="保存修改"
              disabled={!trimmedEditingText || activeOperation !== null}
              onClick={saveEdit}
            >
              <Check size={15} aria-hidden="true" />
            </IconButton>
            <IconButton
              label="取消编辑"
              disabled={activeOperation !== null}
              onClick={cancelEdit}
            >
              <X size={15} aria-hidden="true" />
            </IconButton>
          </div>
        </div>
      ) : (
        <p className="chat-bubble"><LinkifiedText text={message.text} /></p>
      )}

      <div className="chat-turn-submission-footer">
        <span className="chat-turn-submission-status" role="status">
          <StatusIcon
            size={13}
            className={activeOperation !== null ? "chat-spin" : undefined}
            aria-hidden="true"
          />
          <span>{statusText}</span>
        </span>
        {isAcknowledged && submissionState !== "awaiting_final" && !isEditing ? (
          <div className="chat-turn-submission-actions">
            {submissionState === "paused" ? (
              <button
                type="button"
                className="chat-turn-submission-pill-button"
                aria-label="恢复发送"
                disabled={activeOperation !== null}
                onClick={() => {
                  deleteConfirm.reset();
                  void runOperation(
                    "resume",
                    onResume ? () => onResume(submissionId) : undefined
                  );
                }}
              >
                <Play size={12} aria-hidden="true" />
                <span>恢复发送</span>
              </button>
            ) : null}
            {submissionState === "failed" ? (
              <button
                type="button"
                className="chat-turn-submission-pill-button"
                aria-label="重试发送"
                disabled={activeOperation !== null}
                onClick={() => {
                  deleteConfirm.reset();
                  void runOperation(
                    "retry",
                    onRetry ? () => onRetry(submissionId) : undefined
                  );
                }}
              >
                <RotateCcw size={12} aria-hidden="true" />
                <span>重试</span>
              </button>
            ) : null}
            <IconButton
              label="编辑待发文本"
              disabled={activeOperation !== null}
              onClick={() => {
                deleteConfirm.reset();
                setOperationError(null);
                setIsEditing(true);
              }}
            >
              <Pencil size={14} aria-hidden="true" />
            </IconButton>
            {/* 保持同一个原生 <button> 实例切换确认态，防止组件类型切换卸载 DOM 导致键盘 Tab/Enter 焦点丢失。 */}
            <button
              type="button"
              className={isDeleteArmed ? "chat-turn-submission-pill-button" : "chat-turn-submission-icon-button"}
              data-tone={isDeleteArmed ? "danger-confirm" : "danger"}
              aria-label={isDeleteArmed ? "确认删除待发文本" : "删除待发文本"}
              title={isDeleteArmed ? "确认删除待发文本" : "删除待发文本"}
              disabled={activeOperation !== null}
              onClick={() => {
                if (!isDeleteArmed) {
                  deleteConfirm.arm();
                  return;
                }
                deleteConfirm.reset();
                void runOperation(
                  "delete",
                  onDelete ? () => onDelete(submissionId) : undefined
                );
              }}
            >
              {isDeleteArmed ? <span>确认删除</span> : <Trash2 size={14} aria-hidden="true" />}
            </button>
          </div>
        ) : null}
      </div>
      {operationError ? (
        <p className="chat-turn-submission-error" role="alert">{operationError}</p>
      ) : null}
    </div>
  );
}

/**
 * 渲染统一尺寸的队列图标按钮。
 *
 * Args:
 *   props: 无障碍名称、禁用状态、颜色语义、点击动作和图标内容。
 *
 * Returns:
 *   带原生 tooltip 和稳定尺寸的按钮。
 */
function IconButton({
  label,
  disabled,
  tone = "default",
  onClick,
  children
}: {
  label: string;
  disabled: boolean;
  tone?: "default" | "danger";
  onClick(): void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className="chat-turn-submission-icon-button"
      data-tone={tone}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  );
}
