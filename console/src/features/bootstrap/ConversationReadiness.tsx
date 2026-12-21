import type { TtsModelDescriptor } from "../../api/contracts/bootstrap";

/** 显示模型清单给出的播放实测。旧接口和未测模型不推断能力。 */
export function ConversationReadiness({ value }: { value: TtsModelDescriptor["realtime"] }): JSX.Element | null {
  if (!value) return null;
  const source = value.source === "session" ? "本次会话" : value.same_hardware ? "同型号实测" : "参考机";
  const label = value.supported ? "支持实时对话" : "不支持实时对话";
  return (
    <span className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-5">
      <span className="text-muted-foreground">{source} · {value.device}</span>
      <span className={value.supported
        ? "rounded-md bg-primary/10 px-2 font-medium text-primary"
        : "rounded-md bg-muted px-2 font-medium text-foreground"}>
        {label}
      </span>
      <span className="basis-full tabular-nums text-muted-foreground">
        {value.source === "reference" && value.hot_packet_ms !== undefined && `热首包 ${value.hot_packet_ms} ms · `}
        首响 {value.onset_ms} ms · RTF {value.rtf.toFixed(2)} · 播放缺口 {value.interruptions}/{value.samples} 句
      </span>
      {value.memory_note && <span className="basis-full text-muted-foreground">{value.memory_note}</span>}
      {!value.same_hardware && (
        <span className="basis-full text-muted-foreground">本机性能待实测。连续对话后可刷新查看。</span>
      )}
    </span>
  );
}
