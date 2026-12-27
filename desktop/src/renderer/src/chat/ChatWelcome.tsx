import { Bell, Coffee, Lightbulb } from "lucide-react";
import chatMark from "../../../../../assets/chat.png";
import type { CompanionStatusPresentation } from "../companion/companionStatus";

const starters = [
  { icon: Coffee, label: "聊聊今天", text: "今天有件事想跟你聊聊，" },
  { icon: Lightbulb, label: "理理思路", text: "帮我理一下思路，我在想" },
  { icon: Bell, label: "设个提醒", text: "十分钟后提醒我" }
];

export function ChatWelcome({
  status,
  micUnavailable,
  onStart
}: {
  status: CompanionStatusPresentation;
  micUnavailable?: boolean;
  onStart?: (text: string) => void;
}) {
  const idle =
    status.state === "waiting_wake" ||
    status.state === "available" ||
    (micUnavailable && status.state === "listening");
  return (
    <div className="chat-welcome">
      <div className="chat-welcome-art" aria-hidden="true">
        <span className="chat-orbit" />
        <img src={chatMark} alt="" draggable={false} />
        <i />
        <i />
        <i />
      </div>
      <h1>{idle ? "今天想聊点什么？" : status.label}</h1>
      <p>
        {micUnavailable && idle
          ? "有想说的，就打字告诉我吧。"
          : status.state === "waiting_wake"
            ? "可以打字，也可以叫我一声，和我说说话。"
            : status.state === "available"
              ? "直接说话或发消息给我就好。"
              : status.description}
      </p>
      {idle && onStart ? (
        <div className="chat-starters" role="group" aria-label="填入开场白">
          {starters.map(({ icon: Icon, label, text }) => (
            <button type="button" key={label} title={`填入「${text}」`} onClick={() => onStart(text)}>
              <Icon size={16} strokeWidth={1.8} aria-hidden="true" />
              {label}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
