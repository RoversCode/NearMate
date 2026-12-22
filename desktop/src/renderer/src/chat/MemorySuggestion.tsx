import { useCallback, useEffect, useRef, useState } from "react";
import { BookHeart, Check, Pencil } from "lucide-react";
import {
  MemoryRequestError,
  memoryErrorMessage,
  requestMemory,
  type MemorySnapshot
} from "../../../../../shared/personalMemory";

type Props = { baseUrl: string; refreshKey: string };

export function MemorySuggestion({ baseUrl, refreshKey }: Props) {
  const [snapshot, setSnapshot] = useState<MemorySnapshot | null>(null);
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
      setError("");
    } catch {
      // 控制面断开时不显示旧角色的建议，也不阻断聊天。
      if (ticket === version.current) setSnapshot(null);
    }
  }, [baseUrl]);

  useEffect(() => {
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

  if (!snapshot || !current) return null;
  return (
    <aside className="chat-memory" aria-label="长期记忆建议">
      <div className="chat-memory-title">
        <BookHeart size={14} aria-hidden="true" />
        <strong>{snapshot.card_name}可以记住这条偏好吗？</strong>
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
      {current.replaces ? <small>确认后将替换「{current.replaces}」</small> : null}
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
