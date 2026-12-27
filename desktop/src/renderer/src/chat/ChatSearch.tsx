import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Search, X } from "lucide-react";
import type { ChatMessage } from "./chatReducer";

function matches(message: ChatMessage, query: string): boolean {
  if (message.taskResult) {
    const { goal, contentText } = message.taskResult;
    return goal.toLowerCase().includes(query) || contentText.toLowerCase().includes(query);
  }
  return !message.submissionId && !message.agentInteraction && message.text.toLowerCase().includes(query);
}

/** 只在用户查找时扫描已落定的消息。用消息 ID 保持定位，避免新回复到达时跳走。 */
export function useChatSearch(messages: readonly ChatMessage[], visible: boolean) {
  const [text, setText] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);
  const open = text !== null && visible;
  const query = open ? text.trim().toLowerCase() : "";
  const results = useMemo(
    () => (query ? messages.filter((message) => matches(message, query)).map((message) => message.id) : []),
    [messages, query]
  );
  const selected = selectedId === null ? -1 : results.indexOf(selectedId);
  const index = selected < 0 ? results.length - 1 : selected;
  const currentId = results[index] ?? null;

  useEffect(() => {
    if (!visible) {
      previousFocus.current = null;
      setText(null);
    }
  }, [visible]);

  useLayoutEffect(() => {
    if (currentId !== selectedId) setSelectedId(currentId);
  }, [currentId, selectedId]);

  useLayoutEffect(() => {
    if (open) {
      inputRef.current?.focus({ preventScroll: true });
    } else if (previousFocus.current && visible) {
      const target = previousFocus.current;
      previousFocus.current = null;
      (target.isConnected && target !== document.body ? target : triggerRef.current)?.focus({
        preventScroll: true
      });
    }
  }, [open, visible]);

  const show = useCallback(() => {
    if (inputRef.current) {
      inputRef.current.focus({ preventScroll: true });
      inputRef.current.select();
      return;
    }
    previousFocus.current = document.activeElement as HTMLElement | null;
    setText("");
  }, []);

  useEffect(() => {
    if (!visible) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      if ((event.metaKey || event.ctrlKey) && !event.altKey && event.key.toLowerCase() === "f") {
        event.preventDefault();
        show();
      } else if (open && event.key === "Escape") {
        event.preventDefault();
        setText(null);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, visible, show]);

  function step(offset: number) {
    if (results.length) setSelectedId(results[(index + offset + results.length) % results.length]);
  }

  const controls = open ? (
    <div className="chat-search" role="search">
      <Search size={15} aria-hidden="true" />
      <input
        ref={inputRef}
        type="search"
        aria-label="查找本次对话"
        placeholder="查找本次对话"
        value={text}
        maxLength={200}
        onChange={(event) => {
          setText(event.target.value);
          setSelectedId(null);
        }}
        onKeyDown={(event) => {
          if (event.nativeEvent.isComposing || event.keyCode === 229) return;
          if (event.key === "Enter" || event.key === "ArrowUp" || event.key === "ArrowDown") {
            event.preventDefault();
            step(event.key === "ArrowDown" || (event.key === "Enter" && event.shiftKey) ? 1 : -1);
          }
        }}
      />
      <span role="status">{query ? (results.length ? `${index + 1} / ${results.length}` : "无结果") : ""}</span>
      <button
        type="button"
        aria-label="上一条匹配"
        title="上一条（Enter）"
        disabled={results.length < 2}
        onClick={() => step(-1)}
      >
        <ChevronUp size={16} aria-hidden="true" />
      </button>
      <button
        type="button"
        aria-label="下一条匹配"
        title="下一条（Shift + Enter）"
        disabled={results.length < 2}
        onClick={() => step(1)}
      >
        <ChevronDown size={16} aria-hidden="true" />
      </button>
      <button type="button" aria-label="关闭查找" title="关闭查找（Esc）" onClick={() => setText(null)}>
        <X size={15} aria-hidden="true" />
      </button>
    </div>
  ) : messages.length ? (
    <button
      ref={triggerRef}
      type="button"
      aria-label="查找消息"
      aria-keyshortcuts="Meta+F Control+F"
      title={navigator.platform.startsWith("Mac") ? "查找消息（⌘F）" : "查找消息（Ctrl + F）"}
      onClick={show}
    >
      <Search size={18} aria-hidden="true" />
    </button>
  ) : null;

  return { controls, query, currentId };
}
