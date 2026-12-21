import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { parseTtsModelCatalog } from "../../api/contracts/ttsSetup";
import { ttsModelsFixture } from "../../test/ttsSetupFixtures";
import { TtsModelLibrary } from "./TtsModelLibrary";

const reference = { supported: true, source: "reference", same_hardware: true, device: "Apple M5 · 16 GB",
  memory_note: "内存紧张时首响可能变慢。", hot_packet_ms: 83, rtf: 0.45, onset_ms: 251, samples: 36, interruptions: 0 };

function catalog(result: unknown) {
  return parseTtsModelCatalog({ provider: "local_streamvox", configured_model: null,
    models: [{ ...ttsModelsFixture[0], realtime: result }, ttsModelsFixture[1]] });
}

describe("语音模型实时对话判断", () => {
  it.each([
    [reference, "支持实时对话", "同型号实测", "0.45"],
    [{ ...reference, onset_ms: 962, rtf: 0.704 }, "支持实时对话", "同型号实测", "0.70"],
    [{ ...reference, onset_ms: 90, rtf: 0.86, interruptions: 3, supported: false },
      "不支持实时对话", "同型号实测", "0.86"],
    [{ ...reference, source: "session", supported: false, rtf: 1.3, interruptions: 2 },
      "不支持实时对话", "本次会话", "1.30"],
    [{ ...reference, same_hardware: false }, "支持实时对话", "参考机", "0.45"]
  ] as const)("以语音播放实测为准 %#", (reading, label, origin, speed) => {
    render(<TtsModelLibrary models={catalog(reading).models} currentModelId={null} downloadTask={null}
      downloadRunning={false} disabled={false} onDownload={vi.fn()} onPrepare={vi.fn()} />);
    const measured = within(screen.getByRole("article", { name: ttsModelsFixture[0].display_name }));
    expect(measured.getByText(label)).toBeTruthy();
    expect(measured.getByText(new RegExp(origin))).toBeTruthy();
    expect(measured.getByText(new RegExp("RTF " + speed))).toBeTruthy();
    expect(measured.getByText("预计首响 " + reading.onset_ms + " ms")).toBeTruthy();
    if (reading.source === "reference") expect(measured.getByText(/热首包 83 ms/)).toBeTruthy();
    expect(measured.getByText(/内存紧张时首响可能变慢/)).toBeTruthy();
    const unknown = within(screen.getByRole("article", { name: ttsModelsFixture[1].display_name }));
    expect(unknown.queryByText(/支持实时对话/)).toBeNull();
  });

  it("在用的通用模型可以从正式入口升级并试听原生版本", () => {
    const onPrepare = vi.fn();
    const onDownload = vi.fn();
    const model = { ...ttsModelsFixture[0], apple_upgrade: true };
    render(<TtsModelLibrary models={[model]} currentModelId={model.model_id} downloadTask={null}
      downloadRunning={false} disabled={false} onDownload={onDownload} onPrepare={onPrepare} />);
    expect(screen.getByText("当前为通用版")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /升级并试听 Mac 版/ }));
    expect(onPrepare).toHaveBeenCalledWith(model.model_id);
    expect(onDownload).not.toHaveBeenCalled();
  });

  it("不把无效或过期的读数标成支持", () => {
    for (const patch of [{ memory_note: 3 }, { hot_packet_ms: -3 }, { rtf: 0 }, { rtf: Infinity }, { samples: -1 }, { interruptions: 37 }, { onset_ms: NaN },
      { supported: "yes" }, { source: "guess" }, { device: null }, { same_hardware: null }]) {
      expect(() => catalog({ ...reference, ...patch })).toThrow();
    }
  });
});
