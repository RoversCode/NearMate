import { useEffect, useRef, useState } from "react";
import type { AvatarStageLive2dModel, AvatarStageProps, StageRenderState } from "./avatarStageTypes";
import { useLive2dStageModel } from "./useLive2dStageModel";
import { usePixiAvatarStage } from "./usePixiAvatarStage";
import { watchIdleAvatarRate } from "./avatarIdleRate";

export function AvatarStage({
  modelPath,
  assistantStateLabel,
  controlStatusLabel,
  mediaStatusLabel,
  onAvatarTap,
  onPetBoundsChange,
  onActiveLive2dModelChanged,
  onModelReady,
  onModelLoadFailed,
  mode = "panel",
  idle = false,
  presentationProfile,
  diagnosticsBridge
}: AvatarStageProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const onPetBoundsChangeRef = useRef(onPetBoundsChange);
  const onActiveLive2dModelChangedRef = useRef(onActiveLive2dModelChanged);
  const onModelReadyRef = useRef(onModelReady);
  const onModelLoadFailedRef = useRef(onModelLoadFailed);
  const activeModelRef = useRef<AvatarStageLive2dModel | null>(null);
  const activeModelPathRef = useRef<string | null>(null);
  const [activeModelLayoutVersion, setActiveModelLayoutVersion] = useState(0);

  /**
   * renderState 与 renderHint 只属于展示层，不进入全局状态机。
   */
  const [renderState, setRenderState] = useState<StageRenderState>("fallback");
  const [renderHint, setRenderHint] = useState("正在准备虚拟形象资源。");

  useEffect(() => {
    /**
     * 父组件未来如果传入内联回调，也不应该触发 PIXI 舞台重建。
     * 这里仅保存最新回调引用，让模型加载 effect 专注响应 mode 与 modelPath 的真实资源变化。
     */
    onPetBoundsChangeRef.current = onPetBoundsChange;
  }, [onPetBoundsChange]);

  useEffect(() => {
    onActiveLive2dModelChangedRef.current = onActiveLive2dModelChanged;
  }, [onActiveLive2dModelChanged]);

  useEffect(() => {
    onModelReadyRef.current = onModelReady;
  }, [onModelReady]);

  useEffect(() => {
    onModelLoadFailedRef.current = onModelLoadFailed;
  }, [onModelLoadFailed]);

  const { pixiAppRef, pixiReadyVersion } = usePixiAvatarStage({
    activeModelRef,
    activeModelPathRef,
    diagnosticsBridge,
    hostRef,
    onActiveLive2dModelChangedRef,
    onPetBoundsChangeRef,
    setActiveModelLayoutVersion,
    setRenderHint,
    setRenderState
  });

  useLive2dStageModel({
    activeModelLayoutVersion,
    activeModelPathRef,
    activeModelRef,
    diagnosticsBridge,
    hostRef,
    mode,
    modelPath,
    onActiveLive2dModelChangedRef,
    onModelLoadFailedRef,
    onModelReadyRef,
    onPetBoundsChangeRef,
    pixiAppRef,
    pixiReadyVersion,
    presentationProfile,
    setActiveModelLayoutVersion,
    setRenderHint,
    setRenderState
  });

  useEffect(() => {
    const app = pixiAppRef.current;
    if (mode === "pet" && idle && renderState === "ready" && app) {
      return watchIdleAvatarRate(app.ticker);
    }
  }, [idle, mode, modelPath, pixiAppRef, pixiReadyVersion, renderState]);

  if (mode === "pet") {
    return (
      <section className="avatar-stage avatar-stage-pet" aria-label="虚拟形象舞台">
        <div className="avatar-stage-content-pet">
          <div ref={hostRef} className="avatar-canvas avatar-canvas-pet" />

          {renderState !== "ready" ? (
            <div className="avatar-stage-fallback avatar-stage-fallback-pet">
              <strong>
                {renderState === "loading"
                  ? "正在加载虚拟形象"
                  : renderState === "failed"
                    ? "虚拟形象载入失败"
                    : "等待加载虚拟形象"}
              </strong>
              <p>{renderHint}</p>
            </div>
          ) : null}
        </div>
      </section>
    );
  }

  return (
    <section className="avatar-stage">
      <button className="avatar-stage-button" type="button" onClick={onAvatarTap}>
        <div className="stage-meta">
          <div>
            <h1 className="stage-title">虚拟形象预览</h1>
            <p className="stage-subtitle">
              展示当前虚拟形象外观与互动状态。
            </p>
          </div>
          <div className="stage-status-list">
            <span className="status-chip">陪伴状态 · {assistantStateLabel}</span>
            <span className="status-chip">交互状态 · {controlStatusLabel}</span>
            <span className="status-chip">操作提示 · {mediaStatusLabel}</span>
          </div>
        </div>

        <div className="avatar-canvas-shell">
          <div ref={hostRef} className="avatar-canvas" />

          {renderState !== "ready" ? (
            <div className="avatar-stage-fallback">
              <strong>
                {renderState === "loading"
                  ? "正在加载虚拟形象"
                  : renderState === "failed"
                    ? "暂时未能载入虚拟形象"
                    : "等待加载虚拟形象"}
              </strong>
              <p>{renderHint}</p>
            </div>
          ) : null}
        </div>
      </button>
    </section>
  );
}
