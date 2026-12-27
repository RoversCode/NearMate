import {
  type ChangeEvent,
  type Dispatch,
  type FormEvent,
  type KeyboardEvent,
  type RefObject,
  type SetStateAction,
  useCallback,
  useLayoutEffect,
  useRef,
  useState
} from "react";
import { ArrowUp, LoaderCircle, Paperclip } from "lucide-react";
import {
  type ComposerPasteDisposition,
  useComposerPasteTransaction
} from "./useComposerPasteTransaction";

export type ChatComposerAttachment = {
  kind:
    | "clipboard_text"
    | "clipboard_image"
    | "dragged_file"
    | "dragged_folder"
    | "selected_text"
    | "selected_image"
    | "selected_web";
  source: string;
  display_name: string;
  path: string;
  managed_asset_id?: string;
};

export type ChatComposerProps = {
  inputRef?: RefObject<HTMLTextAreaElement>;
  errorMessage: string | null;
  isSubmissionDisabled?: boolean;
  hasStagedMaterials?: boolean;
  draft?: string;
  onDraftChange?(draft: string): void;
  onPasteText?(text: string): Promise<ComposerPasteDisposition>;
  onPasteImage?(): Promise<"material" | "empty" | void>;
  onPasteFiles?(files: File[]): Promise<boolean>;
  onSelectFiles?(files: File[]): Promise<void>;
  onFocus?(): void;
  onSubmit(input: { messageText: string }): Promise<void>;
};

/**
 * ChatComposer 渲染聊天窗口底部输入区。
 * 核心入参是提交状态、错误文案和异步提交回调；输出为可换行输入和发送按钮。
 */
export function ChatComposer({
  inputRef,
  errorMessage,
  isSubmissionDisabled = false,
  hasStagedMaterials = false,
  draft: controlledDraft,
  onDraftChange,
  onPasteText,
  onPasteImage,
  onPasteFiles,
  onSelectFiles,
  onFocus,
  onSubmit
}: ChatComposerProps) {
  const [uncontrolledDraft, setUncontrolledDraft] = useState("");
  const isControlled = controlledDraft !== undefined && onDraftChange !== undefined;
  const draft = isControlled ? controlledDraft : uncontrolledDraft;
  const draftRef = useRef(draft);
  draftRef.current = draft;
  const setDraft: Dispatch<SetStateAction<string>> = useCallback(next => {
    const resolved = typeof next === "function" ? next(draftRef.current) : next;
    if (isControlled) {
      onDraftChange(resolved);
      return;
    }
    setUncontrolledDraft(resolved);
  }, [isControlled, onDraftChange]);
  const [localIsSubmitting, setLocalIsSubmitting] = useState(false);
  const submitInFlightRef = useRef(false);
  const internalRef = useRef<HTMLTextAreaElement>(null);
  const textareaRef = inputRef ?? internalRef;
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const pasteTransaction = useComposerPasteTransaction({
    draft,
    setDraft,
    textareaRef,
    onPasteText,
    onPasteImage,
    onPasteFiles
  });
  const trimmedDraft = draft.trim();
  const isSubmitLocked = localIsSubmitting || pasteTransaction.isResolving;
  const canSubmit = !isSubmissionDisabled && !isSubmitLocked && trimmedDraft.length > 0;
  const activeErrorMessage = pasteTransaction.errorMessage ?? errorMessage;
  const submitButtonTitle = isSubmissionDisabled
    ? (errorMessage ?? "助手当前暂时无法回复")
    : pasteTransaction.isResolving
      ? "正在处理粘贴内容"
      : localIsSubmitting
        ? "正在发送消息"
        : !trimmedDraft
          ? (hasStagedMaterials ? "请先输入你想对材料说的话" : "输入消息后即可发送")
          : "发送（Enter）";

  // 粘贴多行短文本或窗口收起再展开恢复草稿时不会触发 onInput，需随 draft 同步高度。
  useLayoutEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) {
      return;
    }
    if (!draft) {
      textarea.style.height = "44px";
      return;
    }
    textarea.style.height = "auto";
    textarea.style.height = `${Math.max(44, Math.min(textarea.scrollHeight, 112))}px`;
  }, [draft]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();

    if (!canSubmit || submitInFlightRef.current || pasteTransaction.isOccupied()) {
      return;
    }

    submitInFlightRef.current = true;
    // 发送时保持焦点，异步完成时不打断已经转去处理其他事务的用户。
    textareaRef.current?.focus({ preventScroll: true });
    setLocalIsSubmitting(true);

    try {
      await onSubmit({ messageText: draft.trim() });
      setDraft("");
      if (textareaRef.current) {
        textareaRef.current.style.height = "44px";
      }
    } catch {
      /**
       * 失败文案由 runtime 统一提供。
       * 这里保留草稿，方便用户在错误提示下直接重试。
       */
    } finally {
      submitInFlightRef.current = false;
      setLocalIsSubmitting(false);
    }
  }

  /**
   * handleComposerKeyDown 让 Enter 符合聊天软件直觉：直接发送；Shift+Enter 留给换行。
   * 拦截输入法组合期回车，避免中文拼音选词或上屏英文时误发半截消息。
   * 提交仍复用表单 submit 逻辑，保证按钮发送和键盘发送共享同一套锁与错误处理。
   */
  function handleComposerKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.nativeEvent.isComposing || event.keyCode === 229) {
      return;
    }
    if (event.key !== "Enter" || event.shiftKey) {
      return;
    }

    event.preventDefault();
    if (pasteTransaction.isOccupied()) {
      return;
    }
    event.currentTarget.form?.requestSubmit();
  }

  async function handleFileSelection(event: ChangeEvent<HTMLInputElement>): Promise<void> {
    const files = Array.from(event.currentTarget.files ?? []);
    event.currentTarget.value = "";
    if (files.length === 0 || !onSelectFiles) {
      return;
    }
    await onSelectFiles(files);
  }

  return (
    <form className="chat-composer" onSubmit={handleSubmit} aria-busy={isSubmitLocked}>
      {activeErrorMessage ? (
        <p className="chat-composer-error" role="alert">
          {activeErrorMessage}
        </p>
      ) : null}
      <div className="chat-composer-input-row">
        <div className="chat-composer-tools" aria-label="输入材料操作">
          <button
            type="button"
            className="chat-composer-icon-button"
            aria-label="添加文件"
            title={pasteTransaction.isResolving ? "正在处理粘贴内容" : "添加文件"}
            disabled={isSubmitLocked || !onSelectFiles}
            onClick={() => fileInputRef.current?.click()}
          >
            <Paperclip size={19} strokeWidth={1.8} aria-hidden="true" />
          </button>
        </div>
        <textarea
          ref={textareaRef}
          value={draft}
          aria-label="输入消息"
          aria-describedby="chat-composer-keys"
          readOnly={isSubmitLocked}
          rows={1}
          placeholder={hasStagedMaterials ? "想让我对这些材料做什么？" : "输入消息…"}
          onFocus={onFocus}
          onInput={event => {
            pasteTransaction.clearError();
            setDraft(event.currentTarget.value);
          }}
          onKeyDown={handleComposerKeyDown}
          onPaste={event => {
            if (submitInFlightRef.current) event.preventDefault();
            else pasteTransaction.handlePaste(event);
          }}
        />
        <input
          ref={fileInputRef}
          className="chat-composer-file-input"
          type="file"
          multiple
          tabIndex={-1}
          aria-hidden="true"
          onChange={event => void handleFileSelection(event)}
        />
      </div>
      <div className="chat-composer-footer">
        <span id="chat-composer-keys" className="chat-composer-keys">Enter 发送，Shift + Enter 换行</span>
        <button type="submit" disabled={!canSubmit} title={submitButtonTitle}>
          {isSubmitLocked ? (
            <LoaderCircle size={18} className="chat-spin" aria-hidden="true" />
          ) : (
            <ArrowUp size={20} strokeWidth={2.4} aria-hidden="true" />
          )}
          <span className="chat-visually-hidden">{pasteTransaction.isResolving ? "处理中" : isSubmitLocked ? "发送中" : "发送"}</span>
        </button>
      </div>
    </form>
  );
}
