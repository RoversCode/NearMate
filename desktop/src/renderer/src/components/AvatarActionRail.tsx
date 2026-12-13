import { useRef, type CSSProperties } from "react";
import type { AvatarVisibleArea } from "../../../shared/live2dModelTypes";
import type { AvatarDragRegion } from "../avatar/avatarDragRegion";
import { resolveAvatarActionRailRect } from "../avatar/avatarInteractionGeometry";
import { MessageCircle, Settings, SmilePlus, Sparkles, UserRound } from "lucide-react";

type AvatarActionRailProps = {
  visible: boolean;
  petBounds: AvatarDragRegion | null;
  visibleArea?: AvatarVisibleArea | null;
  chatExpanded?: boolean;
  panelOpen?: boolean;
  activeExpressionName?: string | null;
  onOpenChat(): void;
  onOpenModels(options?: { closeOnly?: boolean }): void;
  onOpenConsole(): void;
  onPlayReaction?(): void;
  onPlayExpression?(): void;
  onResetExpression?(): void;
};

type AvatarActionRailLayoutInput = {
  petBounds: AvatarDragRegion | null;
  viewportWidth: number;
  viewportHeight: number;
  visibleArea?: AvatarVisibleArea | null;
  hasReactionButton?: boolean;
  hasExpressionButton?: boolean;
};

/**
 * resolveAvatarActionRailStyle 将动作栏锚定到人物可视侧边，靠右空间不足时自动翻转至左侧。
 *
 * Args:
 *   input: 当前人物边界、窗口尺寸与显示器可见区。
 *
 * Returns:
 *   可直接传给动作栏的绝对定位样式与所在侧边方向。
 */
function resolveAvatarActionRailStyle(
  input: AvatarActionRailLayoutInput
): { style: Pick<CSSProperties, "left" | "top" | "height">; side: "left" | "right" } {
  const rect = resolveAvatarActionRailRect(input);
  const side: "left" | "right" = input.petBounds && rect.x + rect.width <= input.petBounds.x + input.petBounds.width / 2
    ? "left"
    : "right";

  return {
    style: {
      left: rect.x,
      top: rect.y,
      height: rect.height
    },
    side
  };
}

/**
 * AvatarActionRail 渲染虚拟形象侧边的功能动作栏。
 *
 * Args:
 *   props: 可见性、人物边界、可见区、激活状态、功能入口及动作/表情回调。
 *
 * Returns:
 *   三个核心入口（聊天、虚拟形象、控制台）；支持动作或表情的模型额外显示对应入口。
 */
export function AvatarActionRail({
  visible,
  petBounds,
  visibleArea,
  chatExpanded = false,
  panelOpen = false,
  activeExpressionName = null,
  onOpenChat,
  onOpenModels,
  onOpenConsole,
  onPlayReaction,
  onPlayExpression,
  onResetExpression
}: AvatarActionRailProps) {
  const wasPanelOpenOnPointerDownRef = useRef<boolean | null>(null);

  if (!visible) {
    return null;
  }

  const { style, side } = resolveAvatarActionRailStyle({
    petBounds,
    viewportWidth: typeof window === "undefined" ? 66 : window.innerWidth,
    viewportHeight: typeof window === "undefined" ? 66 : window.innerHeight,
    visibleArea,
    hasReactionButton: !!onPlayReaction,
    hasExpressionButton: !!onPlayExpression
  });

  const chatLabel = chatExpanded ? "收起聊天" : "打开聊天";
  const modelsLabel = panelOpen ? "关闭虚拟形象面板" : "切换虚拟形象";
  const expressionTooltip = activeExpressionName
    ? `切换表情（当前：${activeExpressionName}，右键恢复默认）`
    : "切换表情";

  return (
    <div
      className="avatar-action-rail"
      data-avatar-interactive="true"
      data-side={side}
      style={style}
      aria-label="虚拟形象功能栏"
    >
      <button
        className="avatar-action-button"
        data-action="chat"
        data-active={chatExpanded ? "true" : "false"}
        data-tooltip={chatLabel}
        type="button"
        aria-label={chatLabel}
        aria-pressed={chatExpanded}
        title={chatLabel}
        onClick={onOpenChat}
      >
        <MessageCircle aria-hidden="true" size={18} strokeWidth={1.85} />
      </button>
      <button
        className="avatar-action-button"
        data-action="models"
        data-active={panelOpen ? "true" : "false"}
        data-tooltip={modelsLabel}
        type="button"
        aria-label={modelsLabel}
        aria-pressed={panelOpen}
        title={modelsLabel}
        onPointerDown={() => {
          // 按下瞬间记录面板开合：失焦守卫会在 mousedown 后 80ms 提前关闭面板，即使按住超过 340ms 再松手也只应收起而不重开。
          wasPanelOpenOnPointerDownRef.current = panelOpen;
        }}
        onClick={() => {
          const wasOpen = wasPanelOpenOnPointerDownRef.current;
          wasPanelOpenOnPointerDownRef.current = null;
          if (wasOpen) {
            onOpenModels({ closeOnly: true });
            return;
          }
          onOpenModels();
        }}
      >
        <UserRound aria-hidden="true" size={18} strokeWidth={1.85} />
      </button>
      <button
        className="avatar-action-button"
        data-action="console"
        data-tooltip="打开控制台"
        type="button"
        aria-label="打开控制台"
        title="控制台"
        onClick={onOpenConsole}
      >
        <Settings aria-hidden="true" size={18} strokeWidth={1.85} />
      </button>
      {onPlayReaction ? (
        <button
          className="avatar-action-button"
          data-action="reaction"
          data-tooltip="逗一逗"
          type="button"
          aria-label="逗一逗"
          title="逗一逗"
          onClick={onPlayReaction}
        >
          <Sparkles aria-hidden="true" size={18} strokeWidth={1.85} />
        </button>
      ) : null}
      {onPlayExpression ? (
        <button
          className="avatar-action-button"
          data-action="expression"
          data-active={activeExpressionName ? "true" : "false"}
          data-tooltip={activeExpressionName ? `表情：${activeExpressionName}（右键还原）` : "切换表情"}
          type="button"
          aria-label="切换表情"
          title={expressionTooltip}
          onClick={onPlayExpression}
          onContextMenu={event => {
            if (!onResetExpression) return;
            event.preventDefault();
            onResetExpression();
          }}
        >
          <SmilePlus aria-hidden="true" size={18} strokeWidth={1.85} />
        </button>
      ) : null}
    </div>
  );
}
