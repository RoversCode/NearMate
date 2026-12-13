import type { CSSProperties } from "react";

export type AvatarMaterialFeedback = {
  kind: "progress" | "success" | "warning" | "error";
  text: string;
} | null;

export type AvatarMaterialFeedbackToastProps = {
  feedback: AvatarMaterialFeedback;
  style?: CSSProperties;
  /** 底部同时展示语音/待答气泡时向上错开，避免两者重叠遮挡。 */
  stacked?: boolean;
  /** 可选点击入口（如“打开聊天查看原因”支持点击直达聊天窗）。 */
  onClick?(): void;
};

/**
 * AvatarMaterialFeedbackToast 渲染头像窗口的材料交付反馈。
 *
 * Args:
 *   feedback: 最近一次材料交付结果。
 *   style: 可选定位样式；传入后跟随人物可见身体边界，而不是固定在窗口底部。
 *   stacked: 底部已有其他气泡时向上错位显示。
 *   onClick: 可选点击动作；存在时以可交互按钮渲染。
 * Returns:
 *   材料反馈短提示；无状态时不渲染。
 */
export function AvatarMaterialFeedbackToast({
  feedback,
  style,
  stacked = false,
  onClick
}: AvatarMaterialFeedbackToastProps) {
  if (!feedback) {
    return null;
  }

  const className = [
    "avatar-material-feedback-toast",
    `avatar-material-feedback-toast-${feedback.kind}`,
    style ? "avatar-material-feedback-toast-positioned" : null,
    stacked ? "avatar-material-feedback-toast-stacked" : null,
    onClick ? "avatar-material-feedback-toast-actionable" : null
  ].filter(Boolean).join(" ");

  if (onClick) {
    return (
      <button
        type="button"
        className={className}
        data-avatar-interactive="true"
        role="status"
        style={style}
        onClick={onClick}
      >
        {feedback.text}
      </button>
    );
  }

  return (
    <div className={className} role="status" style={style}>
      {feedback.text}
    </div>
  );
}
