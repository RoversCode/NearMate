import type { TtsModelDescriptor } from "../../api/contracts/bootstrap";

export function ConversationRule(): JSX.Element {
  return (
    <p className="text-xs leading-5 text-muted-foreground">
      持续 RTF 小于 1，且供音缺口超过 80 ms 的句子占比不超过 5%，即支持实时对话。
      首响延迟单独显示，从开始合成算到预计听见声音，不含对话模型和声卡的延迟。
    </p>
  );
}

/** 显示模型清单给出的播放实测。旧接口和未测模型不推断能力。 */
export function ConversationReadiness({ value }: { value: TtsModelDescriptor["realtime"] }): JSX.Element | null {
  if (!value) return null;
  const source = value.source === "session" ? "本次会话" : value.same_hardware ? "同型号实测" : "参考机";
  const label = value.supported ? "支持实时对话" : "不支持实时对话";
  const speed = value.rtf < 1 && value.rtf >= 0.995 ? "< 1" : value.rtf.toFixed(2);
  return (
    <span className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs leading-5">
      <span className="text-muted-foreground">{source} · {value.device}</span>
      <span className={value.supported
        ? "rounded-md bg-primary/10 px-2 font-medium text-primary"
        : "rounded-md bg-muted px-2 font-medium text-foreground"}>
        {label}
      </span>
      <span className="flex basis-full flex-wrap items-baseline gap-x-3 gap-y-1 tabular-nums">
        <span className="whitespace-nowrap font-medium">预计首响 {value.onset_ms} ms</span>
        {value.source === "reference" && value.hot_packet_ms !== undefined && (
          <span className="whitespace-nowrap text-muted-foreground">热首包 {value.hot_packet_ms} ms</span>
        )}
      </span>
      <span className="basis-full tabular-nums text-muted-foreground">
        持续 RTF {speed} · 供音缺口 {value.interruptions}/{value.samples} 句
      </span>
      {value.memory_note && <span className="basis-full text-muted-foreground">{value.memory_note}</span>}
      {!value.same_hardware && (
        <span className="basis-full text-muted-foreground">本机性能待实测。连续对话后可刷新查看。</span>
      )}
    </span>
  );
}
