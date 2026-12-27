import { MicOff } from "lucide-react";
import companionAvatarUrl from "../../../../../assets/icon.png";
import { CompanionStatusGlyph } from "../companion/CompanionStatusGlyph";
import type { ChatVoiceState } from "./useChatRuntime";
import {
  createInitialCompanionStatusState,
  projectCompanionStatus,
  type CompanionStatusPresentation
} from "../companion/companionStatus";

/**
 * 展示当前角色的唤醒、回复和任务状态，不承担麦克风控制。
 *
 * @param props 角色名、权威状态与保留兼容的旧语音状态。
 * @returns 右栏中的陪伴状态，手动收起时使用紧凑的标题栏样式。
 */
export function ChatVoiceOrb(props: {
  compact?: boolean;
  micUnavailable?: boolean;
  onOpenSettings?(): void;
  state: ChatVoiceState;
  companionName: string;
  companionStatus?: CompanionStatusPresentation;
}) {
  const fallbackState = createInitialCompanionStatusState();
  fallbackState.connectionStatus = "connected";
  fallbackState.legacyVoice.voiceState = props.state;
  const status = props.companionStatus ?? projectCompanionStatus(fallbackState, []);
  // 空闲态主标签已经直接表达唤醒要求，避免出现“无需再唤醒 / 无需再唤醒”重复文案。
  const shouldShowWakeLabel =
    status.wakeMode !== "unknown" && status.state !== "waiting_wake" && status.state !== "available";
  const micUnavailable = props.micUnavailable && status.state !== "error";
  const replaceWakeHint =
    micUnavailable &&
    (status.state === "available" ||
      status.state === "waiting_wake" ||
      status.state === "listening" ||
      status.state === "syncing");
  const secondary = micUnavailable
    ? replaceWakeHint
      ? null
      : "麦克风未连接"
    : shouldShowWakeLabel
      ? status.wakeLabel
      : null;
  const description = micUnavailable ? "检查麦克风权限和输入设备。" : status.description;
  const identity = (
    <div
      className="chat-presence"
      data-voice-state={replaceWakeHint ? "mic-off" : status.state}
      title={description}
    >
      <span className={`chat-voice-orb chat-voice-orb--${status.state}`} aria-hidden="true">
        <img src={companionAvatarUrl} alt="" draggable={false} />
      </span>
      <div className="chat-voice-copy">
        <strong title={props.companionName}>{props.companionName}</strong>
        <div className="chat-voice-state" role="status">
          {replaceWakeHint ? (
            <MicOff size={13} aria-hidden="true" />
          ) : status.state === "listening" || status.state === "responding" ? (
            <span className="chat-wave" aria-hidden="true">
              <i />
              <i />
              <i />
              <i />
              <i />
            </span>
          ) : (
            <i className="chat-voice-dot" aria-hidden="true" />
          )}
          <span>{replaceWakeHint ? "麦克风未连接" : status.label}</span>
          {secondary && <small>{secondary}</small>}
        </div>
      </div>
      {!props.compact && !micUnavailable && (
        <span className="chat-state-glyph" aria-hidden="true">
          <CompanionStatusGlyph state={status.state} size={19} />
        </span>
      )}
    </div>
  );
  if (props.compact) return identity;

  return (
    <section className="chat-companion" data-state={status.state} aria-label="陪伴状态">
      <h2>陪伴状态</h2>
      {identity}
      {micUnavailable && props.onOpenSettings ? (
        <div className="chat-voice-help">
          <span>文字聊天可用</span>
          <button
            className="chat-voice-settings"
            type="button"
            onClick={props.onOpenSettings}
            title={description}
          >
            检查语音设置
          </button>
        </div>
      ) : (
        <p>{description}</p>
      )}
    </section>
  );
}
