import { useCallback, useEffect, useRef, useState } from "react";

const DEFAULT_CONFIRM_TIMEOUT_MS = 3000;
const DEFAULT_CONFIRM_KEY = "__default__";

export type InlineConfirmController = {
  armedKey: string | null;
  isArmed(key?: string): boolean;
  arm(key?: string): void;
  reset(): void;
};

/**
 * 为高风险按钮提供轻量级原位二次点击确认，超时自动复位，避免弹窗打断。
 *
 * Args:
 *   timeoutMs: 首次点击后保持确认态的毫秒数，默认 3 秒。
 *
 * Returns:
 *   当前待确认标识以及判断、触发和复位方法。
 */
export function useInlineConfirm(
  timeoutMs = DEFAULT_CONFIRM_TIMEOUT_MS
): InlineConfirmController {
  const [armedKey, setArmedKey] = useState<string | null>(null);
  const timerRef = useRef<number | null>(null);

  const clearTimer = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const reset = useCallback(() => {
    clearTimer();
    setArmedKey(null);
  }, [clearTimer]);

  const arm = useCallback((key = DEFAULT_CONFIRM_KEY) => {
    clearTimer();
    setArmedKey(key);
    // 超时后自动退回常规态，避免用户改变主意后误把残留的红按钮当成普通操作。
    timerRef.current = window.setTimeout(() => {
      timerRef.current = null;
      setArmedKey(null);
    }, timeoutMs);
  }, [clearTimer, timeoutMs]);

  const isArmed = useCallback(
    (key = DEFAULT_CONFIRM_KEY) => armedKey === key,
    [armedKey]
  );

  useEffect(() => clearTimer, [clearTimer]);

  return { armedKey, isArmed, arm, reset };
}
