// 基准专用。使用产品的模型、布局、控制器和实际收到的音轨，不截屏、不连接物理输出。
import "pixi.js/unsafe-eval";
import { Application } from "pixi.js";
import { loadCubism5Live2dEngine } from "../../src/renderer/src/lib/live2dRuntime";
import { loadLive2dStageModel } from "../../src/renderer/src/components/live2dStageModelLoader";
import { syncLoadedAvatarStageModelLayout } from "../../src/renderer/src/components/avatarStageLayout";
import { watchIdleAvatarRate } from "../../src/renderer/src/components/avatarIdleRate";
import { getAvatarPresentationProfile } from "../../src/shared/avatarPresentationProfile";
import { DeepSeekAvatarController } from "../../src/renderer/src/lib/deepSeekAvatarController";
import { Live2dLipSyncController } from "../../src/renderer/src/lib/live2dLipSync";

export async function attachStage(element) {
  await loadCubism5Live2dEngine();
  const profile = getAvatarPresentationProfile("DeepSeekChibi");
  const app = new Application();
  await app.init({
    width: profile.windowWidth, height: profile.windowHeight,
    preference: "webgl", resolution: window.devicePixelRatio,
    autoDensity: true, backgroundAlpha: 0, antialias: true
  });
  document.body.appendChild(app.canvas);
  const modelPath = "./live2d/resources/DeepSeekChibi/c_0120.model3.json";
  const model = await loadLive2dStageModel({ app, modelPath });
  model.anchor.set(0.5, 1);
  app.stage.addChild(model);
  syncLoadedAvatarStageModelLayout({ app, model, mode: "pet", presentationProfile: profile });
  const binding = { model, modelPath, ticker: app.ticker };
  const controller = new DeepSeekAvatarController();
  if (!controller.setModelBinding(binding)) throw Error("模型未能绑定");
  controller.setState("available");
  const lips = new Live2dLipSyncController({
    createAudioContext: () => new AudioContext({ sinkId: { type: "none" } })
  });
  lips.setModelBinding(binding);
  lips.setAudioElement(element);

  // 在控制器写入后采样真正的模型更新。页面的 requestAnimationFrame 即使没画模型也会触发。
  const internal = model.internalModel;
  const mouth = internal.getIdSafe("ParamMouthOpenY");
  const canvas = [app.canvas.width, app.canvas.height];
  let ticks, start, lipFrames, fromIdleLimit;
  let resume = watchIdleAvatarRate(app.ticker);
  function observe() {
    if (!ticks) return;
    ticks.push(Math.round((performance.now() - start) * 10) / 10);
    if (internal.coreModel.getParameterValueById(mouth) > 0.1) lipFrames++;
  }
  internal.on("beforeModelUpdate", observe);
  return {
    start() {
      fromIdleLimit = app.ticker.maxFPS > 0;
      resume();
      if (app.ticker.maxFPS !== 0) throw Error("退出待机后绘制仍受限");
      controller.setState("listening");
      ticks = [];
      start = performance.now();
      lipFrames = 0;
    },
    respond() {
      controller.setState("responding");
    },
    finish() {
      const elapsed = Math.round((performance.now() - start) * 10) / 10;
      const sample = { canvas, ticks, elapsed, lipFrames, fromIdleLimit };
      ticks = undefined;
      controller.setState("available");
      resume = watchIdleAvatarRate(app.ticker);
      return sample;
    },
    destroy() {
      resume();
      internal.off("beforeModelUpdate", observe);
      lips.destroy();
      controller.destroy();
      model.destroy();
      app.destroy(true, true);
    }
  };
}
