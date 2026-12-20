import { useLayoutEffect, useRef, type CSSProperties } from "react";
import { isMac } from "../../../../../shared/platformDefaults";

export type AvatarBootstrapBubbleMode = "loading" | "uninitialized" | "backend_unavailable";

type AvatarBootstrapBubbleProps = {
  mode: AvatarBootstrapBubbleMode;
  message?: string;
  onOpenConsole?(): void;
  onRetry?(): void;
  onHeightChange(height: number): void;
  style?: CSSProperties;
};

const AVATAR_BOOTSTRAP_COPY: Record<
  AvatarBootstrapBubbleMode,
  { title: string; description: string }
> = {
  loading: {
    title: "正在检查初始化状态",
    description: "虚拟形象会先显示出来，唤醒、聊天和后台能力将在配置确认后启动。"
  },
  uninitialized: {
    title: "需要先完成初始化",
    description: "请先打开控制台配置对话模型，并完成当前角色语音试听确认。完成前暂不响应唤醒或聊天。"
  },
  backend_unavailable: {
    title: "NearMate 本地服务暂不可用",
    description: "请确认 NearMate 本地服务已启动。恢复连接后即可正常互动。"
  }
};

/**
 * 显示初始化说明和可执行按钮，并把实际高度交给桌宠壳用于避开窗口边缘。
 *
 * Args:
 *   mode: 当前初始化状态，用来选择说明和操作。
 *   message: Backend 确认的运行时进度；没有进度时显示首次配置说明。
 *   onOpenConsole: 打开配置页面；未提供时不显示失效按钮。
 *   onRetry: 重新检查本地服务。
 *   onHeightChange: 内容或宽度变化后接收包含按钮的完整高度。
 *   style: 桌宠壳根据脚部位置与可见区域计算的定位样式。
 * Returns:
 *   不自动消失的初始化引导气泡。
 */
export function AvatarBootstrapBubble({
  mode,
  message,
  onOpenConsole,
  onRetry,
  onHeightChange,
  style
}: AvatarBootstrapBubbleProps) {
  const compact = isMac && mode === "uninitialized" && !message;
  const copy = compact
    ? { title: "开始使用 NearMate", description: "连接对话模型，\n试听并确认角色声音。" }
    : AVATAR_BOOTSTRAP_COPY[mode];
  const bubbleRef = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const bubble = bubbleRef.current;
    if (!bubble) return;
    // 说明换行和按钮都会增加高度，不能再按固定行数定位，否则按钮会掉到窗口外。
    const measureHeight = () => {
      const height = Math.ceil(bubble.getBoundingClientRect().height);
      if (height > 0) onHeightChange(height);
    };
    measureHeight();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measureHeight);
    observer.observe(bubble);
    return () => observer.disconnect();
  }, [mode, message, onHeightChange]);
  /**
   * 未初始化时必须把用户引导到 console；后端不可用时 console 不一定可达，因此只给重试。
   * loading 态没有立即可执行动作，保持纯状态提示，避免用户误以为需要手动处理。
   */
  const shouldShowOpenConsole = mode === "uninitialized" && !!onOpenConsole;
  const shouldShowRetry = mode === "backend_unavailable" && !!onRetry;

  return (
    <div
      ref={bubbleRef}
      className="avatar-bootstrap-bubble"
      data-compact={compact || undefined}
      data-avatar-interactive="true"
      role="dialog"
      aria-label="虚拟形象初始化提示"
      style={style}
    >
      <div>
        <strong>{message ? "正在准备运行环境" : copy.title}</strong>
        <p>{message || copy.description}</p>
      </div>
      {shouldShowOpenConsole || shouldShowRetry ? (
        <div className="avatar-bootstrap-actions">
          {shouldShowOpenConsole ? (
            <button className="avatar-bootstrap-action" type="button" onClick={onOpenConsole}>
              打开控制台
            </button>
          ) : null}
          {shouldShowRetry ? (
            <button className="avatar-bootstrap-action" type="button" onClick={onRetry}>
              重试
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
