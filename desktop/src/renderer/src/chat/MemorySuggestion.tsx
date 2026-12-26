import { useCallback, useEffect, useRef, useState } from "react";
import { BookHeart, Check, Pencil } from "lucide-react";
import {
  MemoryRequestError,
  detailLabel,
  learningDelay,
  type Care,
  memoryErrorMessage,
  requestMemory,
  type MemorySnapshot
} from "../../../../../shared/personalMemory";

type Props = {
  baseUrl: string;
  refreshKey: string;
  allowCare?: boolean;
  quiet?: boolean;
  onChat?(draft: string): void;
};

export function MemorySuggestion({ baseUrl, refreshKey, allowCare = false, quiet = false, onChat }: Props) {
  const [snapshot, setSnapshot] = useState<MemorySnapshot | null>(null);
  const [care, setCare] = useState<Care | null>(null);
  const [edit, setEdit] = useState<{ id: string; card: string; text: string } | null>(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const version = useRef(0);
  const sending = useRef(false);
  const edited = snapshot?.suggestions.find((item) => item.id === edit?.id && edit.card === snapshot.card_id);
  const current = edited ?? snapshot?.suggestions[0];
  const draft = edited && edit ? edit.text : null;

  const refresh = useCallback(async () => {
    if (sending.current) return;
    const ticket = ++version.current;
    try {
      const next = await requestMemory(baseUrl, { pendingOnly: true });
      if (ticket !== version.current) return;
      setSnapshot(next);
      setCare(null);
      setError("");
    } catch {
      // 控制面断开时不显示旧角色的建议，也不阻断聊天。
      if (ticket === version.current) setSnapshot(null);
    }
  }, [baseUrl]);

  useEffect(() => {
    setCare(null);
    void refresh();
    window.addEventListener("focus", refresh);
    return () => {
      version.current++;
      window.removeEventListener("focus", refresh);
    };
  }, [refresh, refreshKey]);

  useEffect(() => {
    if (edit && !edited) setEdit(null);
  }, [edit, edited]);

  useEffect(() => {
    const delay = learningDelay(snapshot);
    if (!delay || pending || edit || document.hidden) return;
    const poll = window.setTimeout(() => void refresh(), delay);
    return () => window.clearTimeout(poll);
  }, [snapshot, refresh, pending, edit]);

  useEffect(() => {
    if (
      !allowCare ||
      quiet ||
      edit ||
      pending ||
      current ||
      !snapshot?.proactive_enabled ||
      !snapshot.recall_enabled ||
      !onChat
    ) {
      setCare(null);
      return;
    }
    // A single use, focused text invitation. Never schedule an assistant turn or TTS here.
    const request = new AbortController();
    let timer: number | undefined;
    const visible = () => !document.hidden && document.hasFocus() && !request.signal.aborted;
    async function claim(data: MemorySnapshot) {
      if (!visible() || sending.current) return;
      const ticket = ++version.current;
      try {
        const next = await requestMemory(baseUrl, {
          pendingOnly: true,
          signal: request.signal,
          write: { current: data, change: { action: "check_in" } }
        });
        if (ticket !== version.current || !visible() || next.card_id !== data.card_id) return;
        setSnapshot(next);
        setCare(next.care ?? null);
      } catch {
        // A role change, a stale snapshot or a closed chat simply skips the invitation.
      }
    }
    const hide = () => {
      window.clearTimeout(timer);
      request.abort();
      setCare(null);
    };
    const postpone = () => {
      window.clearTimeout(timer);
      if (snapshot.care_available && visible()) timer = window.setTimeout(() => void claim(snapshot), 12000);
    };
    postpone();
    window.addEventListener("blur", hide);
    document.addEventListener("visibilitychange", hide);
    window.addEventListener("keydown", postpone);
    window.addEventListener("pointerdown", postpone);
    window.addEventListener("compositionstart", hide);
    return () => {
      request.abort();
      window.clearTimeout(timer);
      window.removeEventListener("blur", hide);
      document.removeEventListener("visibilitychange", hide);
      window.removeEventListener("keydown", postpone);
      window.removeEventListener("pointerdown", postpone);
      window.removeEventListener("compositionstart", hide);
    };
  }, [baseUrl, refreshKey, allowCare, quiet, edit, pending, current, snapshot, onChat]);

  async function decide(action: "confirm" | "dismiss") {
    if (!snapshot || !current || sending.current) return;
    sending.current = true;
    version.current++;
    setPending(true);
    setError("");
    try {
      const next = await requestMemory(baseUrl, {
        pendingOnly: true,
        write: {
          current: snapshot,
          change:
            action === "confirm" && draft !== null
              ? { action, id: current.id, text: draft.trim() }
              : { action, id: current.id }
        }
      });
      setSnapshot(next);
      setEdit(null);
    } catch (failure) {
      if (failure instanceof MemoryRequestError && failure.status === 409) {
        setSnapshot(null);
        sending.current = false;
        await refresh();
      } else {
        setError(memoryErrorMessage(failure));
      }
    } finally {
      sending.current = false;
      setPending(false);
    }
  }

  if (!snapshot || (quiet && !edit)) return null;
  if (!current) {
    if (!care || !allowCare || !onChat) return null;
    return (
      <aside className="chat-memory chat-memory-care" aria-label="主动关心">
        <p>{care.question}</p>
        <div className="chat-memory-actions">
          <button type="button" onClick={() => setCare(null)}>
            先不聊
          </button>
          <button
            type="button"
            className="chat-memory-save"
            onClick={() => {
              onChat("聊聊上次说的「" + care.topic + "」吧");
              setCare(null);
            }}
          >
            聊聊
          </button>
        </div>
      </aside>
    );
  }
  return (
    <aside className="chat-memory" aria-label="长期记忆建议">
      <div className="chat-memory-title">
        <BookHeart size={14} aria-hidden="true" />
        <strong>
          {snapshot.card_name}
          {current.replaces
            ? "可以更新这条记忆吗？"
            : current.origin === "reflection"
              ? "的理解准确吗？"
              : current.details
                ? "可以记住这件事吗？"
                : "可以记住这条偏好吗？"}
        </strong>
        <span>
          {snapshot.suggestions.length > 1 ? snapshot.suggestions.length + " 条待确认" : "仅确认后保存"}
        </span>
      </div>
      {draft === null ? (
        <p>{current.text}</p>
      ) : (
        <input
          autoFocus
          aria-label="记忆内容"
          value={draft}
          maxLength={180}
          disabled={pending}
          onChange={(event) => setEdit({ id: current.id, card: snapshot.card_id, text: event.target.value })}
          onKeyDown={(event) => {
            event.stopPropagation();
            if (event.key === "Escape") setEdit(null);
          }}
        />
      )}
      {current.details && (
        <div className="chat-memory-detail">{detailLabel(current.details, current.avoid_asking)}</div>
      )}
      {current.evidence?.length && current.origin !== "local" ? (
        <details key={current.id} className="chat-memory-evidence">
          <summary>{current.origin === "reflection" ? "查看依据" : "查看原话"}</summary>
          {current.evidence.map((line, index) => (
            <blockquote key={index}>{line}</blockquote>
          ))}
        </details>
      ) : null}
      {current.replaces ? (
        <small>
          确认后将替换「{current.replaces}」
          {current.replaces_details && "（" + detailLabel(current.replaces_details) + "）"}
        </small>
      ) : null}
      {error ? <div role="alert">{error}</div> : null}
      <div className="chat-memory-actions">
        <button type="button" disabled={pending} onClick={() => void decide("dismiss")}>
          忽略
        </button>
        <button
          type="button"
          disabled={pending}
          onClick={() =>
            setEdit(draft === null ? { id: current.id, card: snapshot.card_id, text: current.text } : null)
          }
        >
          <Pencil aria-hidden="true" size={12} />
          {draft === null ? "修改建议" : "取消修改"}
        </button>
        <button
          type="button"
          className="chat-memory-save"
          disabled={pending || (draft !== null && !draft.trim())}
          onClick={() => void decide("confirm")}
        >
          <Check size={13} aria-hidden="true" />
          确认保存
        </button>
      </div>
    </aside>
  );
}
