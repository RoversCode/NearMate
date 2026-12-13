import { CircleCheck, Loader2, TriangleAlert } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { ConsoleLoadState, ControlConnectionState } from "@/app/consoleTypes";

type StatusMeta = {
  label: string;
  variant: "secondary" | "success" | "warning" | "destructive";
  icon: typeof Loader2;
  spin: boolean;
};

const statusMetaByStatus: Record<ConsoleLoadState["status"], StatusMeta> = {
  loading: { label: "加载中", variant: "secondary", icon: Loader2, spin: true },
  ready: { label: "已连接", variant: "success", icon: CircleCheck, spin: false },
  failed: { label: "接口异常", variant: "destructive", icon: TriangleAlert, spin: false }
};

const reconnectingMeta: StatusMeta = {
  label: "重连中",
  variant: "warning",
  icon: Loader2,
  spin: true
};

/**
 * 渲染控制台连接状态徽标，同时反映首屏加载态与控制通道实时连接态。
 *
 * Args:
 *   loadState: 首屏接口加载状态。
 *   connectionState: 控制面 WebSocket 的实时连接状态；未传时默认按已连接展示。
 *
 * Returns:
 *   加载中、已连接、重连中或接口异常四种语义徽标。
 */
export function StatusBadge({
  loadState,
  connectionState = "connected"
}: {
  loadState: ConsoleLoadState;
  connectionState?: ControlConnectionState;
}): JSX.Element {
  // 首屏加载成功后，若控制面 WebSocket 意外断开，必须立即切为重连态，不能继续误报“已连接”。
  const meta =
    loadState.status === "ready" && connectionState === "reconnecting"
      ? reconnectingMeta
      : statusMetaByStatus[loadState.status];
  const Icon = meta.icon;

  return (
    <Badge variant={meta.variant}>
      <Icon aria-hidden="true" className={meta.spin ? "size-3.5 animate-spin" : "size-3.5"} />
      {meta.label}
    </Badge>
  );
}
