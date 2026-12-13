import { useRef } from "react";
import type { AvatarDragRegion } from "../avatar/avatarDragRegion";

/**
 * AvatarDragPoint 表示一次拖拽事件在屏幕坐标系中的位置。
 * 入参来自浏览器 PointerEvent，输出会交给 preload 和主进程计算真实窗口位移。
 * 边界：这里只保留 screenX 与 screenY，避免 renderer 参与窗口边界或显示器坐标决策。
 */
export type AvatarDragPoint = {
  screenX: number;
  screenY: number;
};

type AvatarDragSurfaceProps = {
  bounds: AvatarDragRegion | null;
  onDragStart?(point: AvatarDragPoint): void;
  onDragMove?(point: AvatarDragPoint): void;
  onDragEnd?(): void;
  onTap?(): void;
};

const TAP_MOVEMENT_THRESHOLD_PX = 4;

/**
 * AvatarDragSurface 渲染覆盖在模型可见区域上的透明拖拽层。
 * 核心入参是已换算到窗口坐标系的模型边界；当边界为空时不渲染任何节点。
 * 预期输出是一个不暴露给辅助技术的透明 div，把拖拽坐标和无明显位移的轻点意图分别交给上游。
 * 边界异常由上游几何计算负责规避；非左键输入会被忽略，避免右键或辅助按键误触移动窗口。
 */
export function AvatarDragSurface({
  bounds,
  onDragStart,
  onDragMove,
  onDragEnd,
  onTap
}: AvatarDragSurfaceProps) {
  /**
   * draggingRef 保存当前透明拖拽层是否已经接管一轮拖拽。
   * 使用 ref 而不是 state，是为了避免高频 pointermove 触发 React 重渲染影响拖拽手感。
   */
  const pointerDownRef = useRef(false);
  const primaryButtonReportedRef = useRef(false);
  const draggingRef = useRef(false);
  const dragStartPointRef = useRef<AvatarDragPoint | null>(null);
  const movedBeyondTapThresholdRef = useRef(false);
  const pointerTapHandledRef = useRef(false);

  function abortActivePointerGesture(target?: EventTarget & HTMLDivElement, pointerId?: number): void {
    if (!pointerDownRef.current) {
      return;
    }
    const wasDragging = draggingRef.current;
    pointerDownRef.current = false;
    primaryButtonReportedRef.current = false;
    draggingRef.current = false;
    dragStartPointRef.current = null;
    movedBeyondTapThresholdRef.current = false;
    pointerTapHandledRef.current = false;
    if (target && typeof pointerId === "number") {
      try {
        target.releasePointerCapture?.(pointerId);
      } catch {
        // 浏览器已主动收回指针捕获时忽略重复释放异常。
      }
    }
    if (wasDragging) {
      onDragEnd?.();
    }
  }

  /**
   * 模型尚未加载或 fallback 尚未提供可靠边界时，不创建拖拽层。
   * 这样可以避免把整个透明窗口意外变成拖拽区域，影响按钮点击和鼠标穿透预期。
   */
  if (!bounds) {
    return null;
  }

  return (
    <div
      aria-hidden="true"
      className="avatar-drag-surface"
      data-avatar-interactive="true"
      onPointerDown={event => {
        /**
         * 只允许鼠标左键发起窗口拖拽。
         * 这样可以保留未来右键菜单或其他指针手势的扩展空间，不把所有按键都解释成移动桌宠。
         */
        if (event.button !== 0) {
          return;
        }

        event.preventDefault();
        pointerDownRef.current = true;
        primaryButtonReportedRef.current = (event.buttons & 1) === 1;
        draggingRef.current = false;
        dragStartPointRef.current = { screenX: event.screenX, screenY: event.screenY };
        movedBeyondTapThresholdRef.current = false;
        pointerTapHandledRef.current = false;
        event.currentTarget.setPointerCapture?.(event.pointerId);
      }}
      onPointerMove={event => {
        /**
         * 只有位移超过轻点阈值（4px）后才真正通知主进程开启拖拽，
         * 避免每次普通轻点都触发主进程 drag-start/drag-end 同步写盘。
         */
        if (!pointerDownRef.current) {
          return;
        }
        // 拖拽途中若因 Alt+Tab / 快捷键隐藏而在窗外松开左键，回到窗口上方时主动收口，杜绝无按键粘连移动。
        if (primaryButtonReportedRef.current && (event.buttons & 1) === 0) {
          abortActivePointerGesture(event.currentTarget, event.pointerId);
          return;
        }

        const startPoint = dragStartPointRef.current;
        if (!draggingRef.current) {
          if (
            startPoint === null ||
            Math.hypot(
              event.screenX - startPoint.screenX,
              event.screenY - startPoint.screenY
            ) <= TAP_MOVEMENT_THRESHOLD_PX
          ) {
            return;
          }
          movedBeyondTapThresholdRef.current = true;
          draggingRef.current = true;
          onDragStart?.(startPoint);
        }

        onDragMove?.({ screenX: event.screenX, screenY: event.screenY });
      }}
      onPointerCancel={event => {
        /**
         * 系统取消指针序列时必须主动结束拖拽。
         * 否则窗口穿透状态可能停留在 dragging，导致后续悬停与点击表现不一致。
         */
        abortActivePointerGesture(event.currentTarget, event.pointerId);
      }}
      onLostPointerCapture={() => {
        // 系统切焦或窗口隐藏丢失指针捕获但未派发 pointerup 时，同步收口主进程拖拽态。
        abortActivePointerGesture();
      }}
      onPointerUp={event => {
        /**
         * 鼠标释放代表本轮交互结束：真正拖过才通知主进程落盘，否则按轻点处理。
         */
        if (!pointerDownRef.current) {
          return;
        }

        const startPoint = dragStartPointRef.current;
        const releasedBeyondTapThreshold = startPoint !== null && Math.hypot(
          event.screenX - startPoint.screenX,
          event.screenY - startPoint.screenY
        ) > TAP_MOVEMENT_THRESHOLD_PX;
        movedBeyondTapThresholdRef.current ||= releasedBeyondTapThreshold;
        const wasDragging = draggingRef.current;
        const shouldTriggerTap = !movedBeyondTapThresholdRef.current;
        pointerDownRef.current = false;
        primaryButtonReportedRef.current = false;
        draggingRef.current = false;
        dragStartPointRef.current = null;
        try {
          event.currentTarget.releasePointerCapture?.(event.pointerId);
        } catch {
          // 捕获已被提前释放时忽略异常。
        }
        if (wasDragging) {
          onDragEnd?.();
        }
        if (shouldTriggerTap) {
          pointerTapHandledRef.current = true;
          onTap?.();
        }
      }}
      onClick={() => {
        // Electron 自动化和部分辅助输入只产生 click；真实指针链路已处理时必须去重，避免面板被连续切换两次。
        if (pointerTapHandledRef.current) {
          pointerTapHandledRef.current = false;
          return;
        }
        if (movedBeyondTapThresholdRef.current) {
          movedBeyondTapThresholdRef.current = false;
          return;
        }
        onTap?.();
      }}
      style={{
        left: bounds.x,
        top: bounds.y,
        width: bounds.width,
        height: bounds.height
      }}
    />
  );
}
