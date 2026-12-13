import type { HTMLAttributes } from "react";
import type { BootstrapBlockedReason } from "../bootstrap/useBootstrapStatus";

type BootstrapBlockedViewReason = BootstrapBlockedReason | "loading";

export type BootstrapBlockedViewProps = {
  /**
   * reason 表示当前阻断或连接原因；支持 loading 态避免连接建立前误报断线。
   */
  reason: BootstrapBlockedViewReason;
  /** Backend 已确认的运行时进度；没有进度时继续显示对应说明。 */
  message?: string;
  /**
   * windowLabel 是当前窗口展示名，显示在顶部眉标处。
   */
  windowLabel: string;
  /**
   * onRetry 负责重新触发 bootstrap 探测。
   */
  onRetry(): void;
  /**
   * onOpenConsole 负责请求桌面壳打开本地控制台；未提供时隐藏入口按钮。
   */
  onOpenConsole?(): void;
  /**
   * onClose 负责关闭或收起当前无边框窗口；未提供时隐藏右上角关闭按钮。
   */
  onClose?(): void;
  /**
   * closeLabel 是右上角关闭按钮的无障碍标签与悬浮提示，默认为「关闭」。
   */
  closeLabel?: string;
  /**
   * headerDragProps 让无边框窗口在阻断态也能拖动顶部栏移动位置。
   */
  headerDragProps?: Pick<
    HTMLAttributes<HTMLDivElement>,
    "onPointerDown" | "onPointerMove" | "onPointerUp" | "onPointerCancel" | "onLostPointerCapture" | "onClick"
  >;
};

const BOOTSTRAP_BLOCKED_COPY: Record<
  BootstrapBlockedViewReason,
  { pill: string; title: string; description: string }
> = {
  loading: {
    pill: "连接中",
    title: "正在连接 NearMate 本地服务",
    description: "正在确认初始化状态与本机服务连接，请稍候。"
  },
  uninitialized: {
    pill: "待初始化",
    title: "需要先完成初始化",
    description: "请先在控制台完成对话模型配置和当前角色语音试听确认。完成后即可开始使用。"
  },
  backend_unavailable: {
    pill: "暂未连接",
    title: "NearMate 本地服务暂不可用",
    description: "暂时无法连接到 NearMate 本地服务。请确认服务已启动，再点击重试。"
  }
};

/**
 * 显示连接中、待初始化或服务暂不可用提示，就绪前不挂载业务界面。
 *
 * Args:
 *   reason: 当前阻断或加载状态，用于选择中文人话文案与可执行入口。
 *   message: Backend 确认的资源准备进度；缺失时显示对应说明。
 *   windowLabel: 当前窗口展示名。
 *   onRetry: 重新读取本地服务状态。
 *   onOpenConsole: 可选的控制台入口。
 *   onClose: 可选的关闭/收起窗口入口。
 *   closeLabel: 关闭按钮的提示文案。
 * Returns:
 *   带中文状态说明和可执行按钮的阻断界面。
 */
export function BootstrapBlockedView({
  reason,
  message,
  windowLabel,
  onRetry,
  onOpenConsole,
  onClose,
  closeLabel = "关闭",
  headerDragProps
}: BootstrapBlockedViewProps) {
  const copy = BOOTSTRAP_BLOCKED_COPY[reason];
  // 只有未初始化且调用方提供了桥接时才显示控制台入口；加载中不需要让用户手动点重试。
  const shouldShowOpenConsole = reason === "uninitialized" && !!onOpenConsole;
  const shouldShowRetry = reason !== "loading";

  return (
    <main className="panel-shell" data-window="bootstrap-blocked">
      <section className="bootstrap-blocked-panel" role="status" aria-live="polite">
        <div className="bootstrap-blocked-header" {...headerDragProps}>
          <div>
            <p className="bootstrap-blocked-eyebrow">{windowLabel}</p>
            <h1>{message ? "正在准备运行环境" : copy.title}</h1>
          </div>
          {onClose ? (
            <button
              className="bootstrap-blocked-close"
              type="button"
              aria-label={closeLabel}
              title={closeLabel}
              onPointerDown={event => event.stopPropagation()}
              onClick={onClose}
            >
              ×
            </button>
          ) : null}
        </div>
        <div className="bootstrap-blocked-card">
          <span className={`bootstrap-blocked-pill bootstrap-blocked-pill--${reason}`}>{copy.pill}</span>
          <p className="bootstrap-blocked-summary">{message || copy.description}</p>
          {shouldShowOpenConsole || shouldShowRetry ? (
            <div className="bootstrap-blocked-actions">
              {shouldShowOpenConsole ? (
                <button
                  className="bootstrap-blocked-action bootstrap-blocked-action--primary"
                  type="button"
                  onClick={onOpenConsole}
                >
                  打开控制台
                </button>
              ) : null}
              {shouldShowRetry ? (
                <button className="bootstrap-blocked-action" type="button" onClick={onRetry}>
                  重试
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      </section>
    </main>
  );
}
