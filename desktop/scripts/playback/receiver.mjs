import { AssistantAudioPlayback } from "../../src/renderer/src/lib/assistantAudioPlayback";
import { createDefaultLiveKitRoom } from "../../src/renderer/src/lib/livekitRoomConfig";
import { isAssistantAudioTrack } from "../../src/renderer/src/lib/livekitRoomTrack";

const { send, receive } = window.probe;
const room = createDefaultLiveKitRoom();
const player = new AssistantAudioPlayback(document);
player.setMuted(true);

let context, receiver, meter, first, lost, stage;
const fail = () => send({ kind: "error" });

async function attach(track) {
  await player.playTrack(track);
  const element = document.querySelector("audio[data-companion-assistant-audio]");
  if (!element?.muted || !element.srcObject || !track.receiver) throw Error("音轨未就绪");
  receiver = track.receiver;
  context = new AudioContext({ sampleRate: 48000, sinkId: { type: "none" } });
  if (context.sinkId?.type !== "none") throw Error("静默输出不可用");
  await context.audioWorklet.addModule("./meter.js");
  await context.resume();
  const source = context.createMediaStreamSource(element.srcObject);
  meter = new AudioWorkletNode(context, "onset");
  source.connect(meter).connect(context.destination);
  if (import.meta.env.VITE_NEARMATE_PLAYBACK_AVATAR === "1") {
    const { attachStage } = await import("./stage.mjs");
    stage = await attachStage(element);
  }
  meter.port.onmessage = event => {
    if (event.data === "armed") send({ kind: "armed" });
    else {
      first = performance.now();
      stage?.respond();
    }
  };
  send({ kind: "ready" });
}

async function packetsLost() {
  const report = await receiver.getStats();
  for (const item of report.values()) {
    if (item.type === "inbound-rtp" && item.kind === "audio") return item.packetsLost;
  }
  throw Error("未取得接收端统计");
}

async function command(input) {
  switch (input.action) {
    case "clock":
      send({ kind: "clock", time: performance.now() });
      break;
    case "start":
      room.on("trackSubscribed", (track, publication) => {
        if (isAssistantAudioTrack(track, publication)) attach(track).catch(fail);
      });
      await room.connect(input.url, input.access, { rtcConfig: { iceServers: [] } });
      break;
    case "arm":
      lost = await packetsLost();
      first = undefined;
      stage?.start();
      meter.port.postMessage("reset");
      break;
    case "read":
      send({ kind: "read", time: first, stage: stage?.finish(), packetsLost: (await packetsLost()) - lost });
      break;
    case "quit":
      stage?.destroy();
      player.release();
      await context?.close();
      await room.disconnect();
      send({ kind: "closed" });
      break;
  }
}

receive(input => command(input).catch(fail));
send({ kind: "init" });
