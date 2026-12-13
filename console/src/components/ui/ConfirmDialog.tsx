import type { ReactNode } from "react";

import { Button } from "./button";
import { InlineBanner } from "./InlineBanner";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle
} from "./dialog";

export type ConfirmDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: ReactNode;
  /** 确认请求失败时在弹窗内就近展示的错误说明，避免被模态遮罩挡在底层页面。 */
  errorMessage?: string | null;
  confirmLabel?: string;
  cancelLabel?: string;
  /** 可选次要操作按钮（例如“仅激活角色卡”），位于取消与主确认之间。 */
  secondaryLabel?: string;
  variant?: "destructive" | "default";
  pending?: boolean;
  onConfirm: () => void | Promise<void>;
  onSecondary?: () => void | Promise<void>;
  onCancel?: () => void;
};

/**
 * 渲染统一确认弹窗，用于删除、丢弃草稿、多选项确认等关键交互。
 *
 * Args:
 *   open: 弹窗是否可见。
 *   onOpenChange: 打开状态变化回调。
 *   title: 弹窗标题，直接说明待确认动作。
 *   description: 后果说明或上下文内容。
 *   errorMessage: 可选操作失败提示；非空时直接渲染在弹窗内部。
 *   confirmLabel: 主确认按钮文案，默认为“确认”。
 *   cancelLabel: 取消按钮文案，默认为“取消”。
 *   secondaryLabel: 可选中间动作文案，搭配 onSecondary 使用。
 *   variant: 主确认按钮语义，destructive 用于删除/丢弃类操作。
 *   pending: 请求提交中时锁死关闭与重复点击，防止中途误关丢失反馈。
 *   onConfirm: 点击主确认按钮的回调。
 *   onSecondary: 点击可选次要按钮的回调。
 *   onCancel: 用户主动取消或关闭弹窗时的回调。
 *
 * Returns:
 *   基于 Radix Dialog 的模态确认对话框。
 */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  errorMessage = null,
  confirmLabel = "确认",
  cancelLabel = "取消",
  secondaryLabel,
  variant = "default",
  pending = false,
  onConfirm,
  onSecondary,
  onCancel
}: ConfirmDialogProps): JSX.Element {
  function handleOpenChange(nextOpen: boolean): void {
    // 操作执行中不允许通过遮罩、Esc 或右上角关闭，避免状态与实际请求脱节。
    if (pending && !nextOpen) {
      return;
    }
    if (!nextOpen) {
      onCancel?.();
    }
    onOpenChange(nextOpen);
  }

  return (
    <Dialog onOpenChange={handleOpenChange} open={open}>
      <DialogContent
        onEscapeKeyDown={(event) => {
          if (pending) {
            event.preventDefault();
          }
        }}
        onInteractOutside={(event) => {
          if (pending) {
            event.preventDefault();
          }
        }}
        onPointerDownOutside={(event) => {
          if (pending) {
            event.preventDefault();
          }
        }}
        showCloseButton={!pending}
      >
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription asChild={typeof description !== "string"}>
            {typeof description === "string" ? description : <div>{description}</div>}
          </DialogDescription>
        </DialogHeader>
        {errorMessage ? <InlineBanner message={errorMessage} tone="error" /> : null}
        <DialogFooter>
          <Button
            disabled={pending}
            onClick={() => handleOpenChange(false)}
            type="button"
            variant="outline"
          >
            {cancelLabel}
          </Button>
          {secondaryLabel !== undefined && onSecondary !== undefined ? (
            <Button
              disabled={pending}
              onClick={() => void onSecondary()}
              type="button"
              variant="secondary"
            >
              {secondaryLabel}
            </Button>
          ) : null}
          <Button
            disabled={pending}
            onClick={() => void onConfirm()}
            type="button"
            variant={variant === "destructive" ? "destructive" : "default"}
          >
            {pending ? "处理中…" : confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
