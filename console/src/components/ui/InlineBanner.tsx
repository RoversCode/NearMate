import type { ReactNode } from "react";
import { AlertCircle, CircleCheck, Info, TriangleAlert, X, type LucideIcon } from "lucide-react";

import { cn } from "@/lib/utils";
import { Button } from "./button";

type InlineBannerTone = "error" | "warning" | "success" | "info";

export type InlineBannerProps = {
  tone: InlineBannerTone;
  title?: string;
  message: ReactNode;
  onRetry?: () => void;
  retryLabel?: string;
  onDismiss?: () => void;
  action?: ReactNode;
  className?: string;
};

const toneConfigByTone: Record<
  InlineBannerTone,
  { containerClass: string; iconClass: string; icon: LucideIcon }
> = {
  error: {
    containerClass: "border-destructive/30 bg-destructive/10 text-destructive",
    iconClass: "text-destructive",
    icon: AlertCircle
  },
  warning: {
    containerClass: "border-warning/30 bg-warning/10 text-warning",
    iconClass: "text-warning",
    icon: TriangleAlert
  },
  success: {
    containerClass: "border-success/30 bg-success/10 text-success",
    iconClass: "text-success",
    icon: CircleCheck
  },
  info: {
    containerClass: "border-border bg-muted/50 text-foreground",
    iconClass: "text-muted-foreground",
    icon: Info
  }
};

/**
 * 渲染统一的行内反馈横幅，替代分散的裸文字报错、提醒与成功提示。
 *
 * Args:
 *   tone: 语义档位（error/warning/success/info），统一映射设计令牌，兼容深浅色主题。
 *   title: 可选短标题。
 *   message: 核心提示内容。
 *   onRetry: 可选重试动作回调，传入时展示重试按钮。
 *   retryLabel: 重试按钮文案，默认为“重试”。
 *   onDismiss: 可选关闭回调，传入时展示右上角关闭按钮。
 *   action: 可选自定义附加操作节点。
 *   className: 附加容器样式。
 *
 * Returns:
 *   可访问且语义一致的提示条组件。
 */
export function InlineBanner({
  tone,
  title,
  message,
  onRetry,
  retryLabel = "重试",
  onDismiss,
  action,
  className
}: InlineBannerProps): JSX.Element {
  const { containerClass, iconClass, icon: Icon } = toneConfigByTone[tone];

  return (
    <div
      className={cn(
        "flex flex-wrap items-start justify-between gap-3 rounded-lg border px-4 py-3 text-sm",
        containerClass,
        className
      )}
      role={tone === "error" ? "alert" : "status"}
    >
      <div className="flex min-w-0 flex-1 items-start gap-2.5">
        <Icon aria-hidden="true" className={cn("mt-0.5 size-4 shrink-0", iconClass)} />
        <div className="min-w-0 space-y-1">
          {title !== undefined ? <p className="font-medium leading-5">{title}</p> : null}
          <div className="break-words leading-relaxed">{message}</div>
        </div>
      </div>
      {(onRetry !== undefined || action !== undefined || onDismiss !== undefined) ? (
        <div className="flex shrink-0 items-center gap-2">
          {action}
          {onRetry !== undefined ? (
            <Button onClick={onRetry} size="sm" type="button" variant="outline">
              {retryLabel}
            </Button>
          ) : null}
          {onDismiss !== undefined ? (
            <button
              aria-label="关闭提示"
              className="rounded-md p-1 opacity-75 transition-opacity hover:opacity-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              onClick={onDismiss}
              type="button"
            >
              <X aria-hidden="true" className="size-4" />
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
