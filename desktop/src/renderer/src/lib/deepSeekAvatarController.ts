import type { CompanionDisplayState } from "../companion/companionStatus";
import type { Live2dLipSyncModelBinding } from "./live2dLipSync";

type Reaction = "Hammer" | "BubbleGum" | "SprayWater" | "OpenCase" | "Selfie" | "SelfieQuick" | "Ketchup";
type ParameterValues = Readonly<Record<string, number>>;

// 只有吹泡泡会占用独立嘴部美术；说话时跳过它，其他动作仍由原有口型控制器驱动嘴巴。
const REACTIONS: readonly Reaction[] = ["Hammer", "Selfie", "SelfieQuick", "Ketchup", "BubbleGum", "SprayWater", "OpenCase"];
// 这些名称直接来自 c_0120.model3.json，交给引擎按名称懒加载对应的 exp3 文件。
const EXPRESSIONS: readonly string[] = [
  "脸红", "爱心眼", "星星眼", "情绪花花", "心跳", "开心兴奋", "悲伤", "大哭", "生气", "晕晕",
  "流汗", "问号", "感叹号", "阴暗", "调皮", "闭眼口水", "吐魂", "吐舌", "呆呆眼", "冒爱心",
  "圆眼镜", "方眼镜", "椭圆眼镜", "墨镜", "头箍", "单边马尾", "蝴蝶结贴纸", "猫猫贴纸", "兔兔贴纸",
  "头顶鲸", "鲸鱼放桌上", "桌面巴菲", "蛋包饭", "桌面粉魔爪", "魔爪换色", "双手比耶", "喵喵手",
  "手机换色", "深色桌布", "画笔", "橡皮", "撤回", "点菜按下", "挤番茄酱"
];
const STATE_PARAMETERS: Partial<Record<CompanionDisplayState, ParameterValues>> = {
  listening: { ParamCheek16: 1 },
  thinking: { ParamCheek74: 1 },
  waiting_user: { ParamCheek74: 1 },
  responding: { ParamCheek76: 1, ParamMouthForm: 1 },
  working: { pointZ: 1 }
};

/** 控制器只依赖动作和参数接口，保持与 Pixi 画布及 Web Audio 生命周期分离。 */
type ReactionModel = {
  destroyed?: boolean;
  autoFocus: boolean;
  autoHitTest: boolean;
  motion(group: string, index: number, priority: number, options: { loop: boolean }): Promise<boolean>;
  expression?(id?: number | string): Promise<boolean>;
  internalModel: {
    getIdSafe(id: string): unknown;
    on(event: "beforeModelUpdate", listener: () => void): unknown;
    off(event: "beforeModelUpdate", listener: () => void): unknown;
    coreModel: {
      getModel(): { parameters: { values: Float32Array; defaultValues: Float32Array } };
      saveParameters(): void;
      setParameterValueById(id: unknown, value: number, weight: number): void;
    };
    motionManager: {
      loadMotion(group: string, index: number): Promise<unknown>;
      stopAllMotions(): void;
      on(event: "motionFinish", listener: () => void): unknown;
      off(event: "motionFinish", listener: () => void): unknown;
      expressionManager?: {
        resetExpression(): void;
        definitions?: readonly unknown[];
      };
    };
  };
};

type BoundModel = {
  model: ReactionModel;
  baseline: Float32Array;
  autoFocus: boolean;
  autoHitTest: boolean;
};

type ActiveReaction = {
  generation: number;
  requested: Reaction;
  runningStep: Reaction | null;
};

type ControllerOptions = {
  reportDiagnostic?(level: "warn", message: string, details?: unknown): void;
  onExpressionStateChanged?(activeExpressionName: string | null): void;
};

/**
 * 管理大肥鱼的状态表情和一次性动作，不参与语音合成、聊天或窗口移动。
 *
 * @param options 可选诊断出口；动作失败时保留模型并恢复待机。
 */
export class DeepSeekAvatarController {
  private binding: BoundModel | null = null;
  private state: CompanionDisplayState = "syncing";
  private generation = 0;
  private reaction: ActiveReaction | null = null;
  private nextReactionIndex = 0;
  private nextExpressionIndex = 0;
  private activeExpressionName: string | null = null;
  private expressionGeneration = 0;
  private pendingStart: Promise<void> = Promise.resolve();

  constructor(private readonly options: ControllerOptions = {}) {}

  /**
   * 绑定舞台上已提交的模型；其他模型继续使用原来的行为。
   *
   * @param binding 实际模型、ticker 和资源路径；null 表示模型即将离开舞台。
   * @returns 当前模型是否支持大肥鱼专属动作。
   */
  setModelBinding(binding: Live2dLipSyncModelBinding | null): boolean {
    this.releaseBinding();
    if (!binding?.modelPath?.replaceAll("\\", "/").match(/\/DeepSeekChibi\/c_0120\.model3\.json(?:[?#]|$)/)) {
      return false;
    }

    const model = binding.model as unknown as ReactionModel;
    const internal = model.internalModel;
    if (typeof model.motion !== "function" || typeof internal?.coreModel?.getModel !== "function"
      || typeof internal?.motionManager?.loadMotion !== "function") {
      this.options.reportDiagnostic?.("warn", "avatar.reaction_model_unsupported");
      return false;
    }

    const parameters = internal.coreModel.getModel().parameters;
    this.binding = {
      model,
      baseline: new Float32Array(parameters.defaultValues),
      autoFocus: model.autoFocus,
      autoHitTest: model.autoHitTest
    };
    this.nextExpressionIndex = 0;
    this.activeExpressionName = null;
    this.expressionGeneration += 1;
    // 保留引擎的鼠标跟随，让大肥鱼会自然转头；关闭自动点按，点击和拖动仍由 NearMate 自己的热区处理。
    model.autoFocus = true;
    model.autoHitTest = false;
    internal.on("beforeModelUpdate", this.applyPresentation);
    internal.motionManager.on("motionFinish", this.handleMotionFinished);
    this.restorePose();
    return true;
  }

  /**
   * 判断当前已提交的大肥鱼是否真的挂载了可用的 exp3 表情管理器。
   *
   * @returns 同时具备 expression 方法和至少一个模型表情定义时返回 true。
   */
  supportsExpressions(): boolean {
    const binding = this.binding;
    const definitions = binding?.model.internalModel.motionManager.expressionManager?.definitions;
    return typeof binding?.model.expression === "function" && (definitions?.length ?? 0) > 0;
  }

  /**
   * 循环播放模型内置的下一个表情，一轮结束后回到默认表情，避免用户无法取消常驻 exp3 覆盖。
   *
   * Returns:
   *   切换后的表情名称；恢复为默认表情或能力不可用时返回 null。
   */
  playNextExpression(): string | null {
    const binding = this.binding;
    if (!binding || !this.supportsExpressions()) {
      return null;
    }

    const totalSlots = EXPRESSIONS.length + 1;
    const slot = this.nextExpressionIndex++ % totalSlots;
    // 最后一档回到默认表情，让连续点按也能闭环收回。
    if (slot === EXPRESSIONS.length) {
      this.resetExpression();
      return null;
    }

    const expressionName = EXPRESSIONS[slot];
    const generation = ++this.expressionGeneration;
    const expression = binding.model.expression;
    if (typeof expression !== "function") {
      return null;
    }

    this.activeExpressionName = expressionName;
    void expression.call(binding.model, expressionName).then(succeeded => {
      if (!this.isCurrentExpression(binding, generation)) {
        return;
      }
      if (!succeeded) {
        this.activeExpressionName = null;
        this.options.onExpressionStateChanged?.(null);
        this.options.reportDiagnostic?.("warn", "avatar.expression_failed", { expressionName });
      }
    }).catch(error => {
      if (this.isCurrentExpression(binding, generation)) {
        this.activeExpressionName = null;
        this.options.onExpressionStateChanged?.(null);
        this.options.reportDiagnostic?.("warn", "avatar.expression_failed", { expressionName, error });
      }
    });
    return expressionName;
  }

  /**
   * 立即恢复大肥鱼默认表情，并重置表情轮换位置。
   */
  resetExpression(): void {
    const binding = this.binding;
    this.expressionGeneration += 1;
    this.activeExpressionName = null;
    this.nextExpressionIndex = 0;
    if (!binding || binding.model.destroyed) {
      return;
    }
    binding.model.internalModel.motionManager.expressionManager?.resetExpression();
  }

  /**
   * 返回当前手动开启的表情名称；处于默认表情时返回 null。
   */
  getActiveExpressionName(): string | null {
    return this.activeExpressionName;
  }

  /**
   * 跟随已有的当前角色状态更新表情，不另行推断业务状态。
   *
   * @param state Chat 与 Avatar 共用的当前角色状态。
   * @returns 无返回值；状态变化会取消尚未完成的逗趣动作。
   */
  setState(state: CompanionDisplayState): void {
    if (this.state === state) return;
    this.state = state;
    this.cancelReaction();
  }

  /**
   * 轻点角色时给出敲锤子的反馈；打开聊天仍由调用方负责。
   *
   * @returns 无返回值；没有绑定大肥鱼时不产生副作用。
   */
  reactToTap(): void {
    this.requestReaction("Hammer");
  }

  /**
   * 按顺序播放下一个逗趣动作，连续点击只保留最后一次请求。
   *
   * @returns 无返回值；说话时自动跳过会遮住嘴巴的吹泡泡。
   */
  playNextReaction(): void {
    if (!this.binding) return;
    let reaction = REACTIONS[this.nextReactionIndex++ % REACTIONS.length];
    if (reaction === "BubbleGum" && this.state === "responding") {
      reaction = REACTIONS[this.nextReactionIndex++ % REACTIONS.length];
    }
    this.requestReaction(reaction);
  }

  /**
   * 取消异步动作并移除模型事件订阅。
   *
   * @returns 无返回值；可重复调用，迟到的加载结果不会再操作模型。
   */
  destroy(): void {
    this.releaseBinding();
  }

  private requestReaction(requested: Reaction): void {
    if (!this.binding) return;
    this.cancelReaction();
    this.reaction = { generation: this.generation, requested, runningStep: null };
    void this.startStep(requested === "Selfie" ? "OpenCase" : requested, this.reaction);
  }

  private async startStep(group: Reaction, reaction: ActiveReaction): Promise<void> {
    const binding = this.binding;
    if (!binding) return;
    try {
      const motion = await binding.model.internalModel.motionManager.loadMotion(group, 0);
      if (!this.isCurrent(binding, reaction)) return;
      if (!motion) throw new Error(`无法加载动作：${group}`);

      // 启动本身也是异步操作。串行完成它，防止旧请求的迟到清理误停新动作。
      const task = this.pendingStart.then(async () => {
        if (!this.isCurrent(binding, reaction)) return;
        const started = await binding.model.motion(group, 0, 3, { loop: false });
        if (!this.isCurrent(binding, reaction)) {
          if (this.binding === binding && !binding.model.destroyed) this.restorePose();
          return;
        }
        if (!started) throw new Error(`动作未能启动：${group}`);
        reaction.runningStep = group;
      });
      this.pendingStart = task.catch(() => undefined);
      await task;
    } catch (error) {
      if (!this.isCurrent(binding, reaction)) return;
      this.options.reportDiagnostic?.("warn", "avatar.reaction_failed", { group, error });
      this.cancelReaction();
    }
  }

  private isCurrent(binding: BoundModel, reaction: ActiveReaction): boolean {
    return this.binding === binding && !binding.model.destroyed
      && this.reaction === reaction && this.generation === reaction.generation;
  }

  private readonly handleMotionFinished = (): void => {
    const binding = this.binding;
    const reaction = this.reaction;
    if (!binding || !reaction?.runningStep || !this.isCurrent(binding, reaction)) return;
    const finishedStep = reaction.runningStep;
    reaction.runningStep = null;

    // 引擎会在帧内发完成事件；等它完成状态收尾后再切下一动作或恢复参数。
    queueMicrotask(() => {
      if (!this.isCurrent(binding, reaction)) return;
      if (reaction.requested === "Selfie" && finishedStep === "OpenCase") {
        void this.startStep("Selfie", reaction);
        return;
      }
      this.cancelReaction();
    });
  };

  private readonly applyPresentation = (): void => {
    const binding = this.binding;
    if (!binding || binding.model.destroyed) return;
    const values = this.reaction
      ? this.reaction.requested === "SprayWater" ? { jingyu: 1 } : {}
      : STATE_PARAMETERS[this.state] ?? {};
    const internal = binding.model.internalModel;
    for (const [id, value] of Object.entries(values)) {
      // 临时表情写在最终渲染前，不累计 Add 偏移，也不碰语音使用的 MouthOpenY。
      internal.coreModel.setParameterValueById(internal.getIdSafe(id), value, 1);
    }
  };

  private cancelReaction(): void {
    this.generation += 1;
    this.reaction = null;
    this.restorePose();
  }

  private restorePose(): void {
    const binding = this.binding;
    if (!binding || binding.model.destroyed) return;
    const internal = binding.model.internalModel;
    internal.motionManager.stopAllMotions();
    internal.coreModel.getModel().parameters.values.set(binding.baseline);
    internal.coreModel.saveParameters();
    // 下一帧由引擎正常请求 Idle；不保留手机、锤子或番茄酱的最后一帧。
  }

  private releaseBinding(): void {
    this.generation += 1;
    this.reaction = null;
    this.activeExpressionName = null;
    this.nextExpressionIndex = 0;
    this.expressionGeneration += 1;
    this.pendingStart = Promise.resolve();
    const binding = this.binding;
    if (!binding) return;
    const internal = binding.model.internalModel;
    internal.off("beforeModelUpdate", this.applyPresentation);
    internal.motionManager.off("motionFinish", this.handleMotionFinished);
    this.restorePose();
    if (!binding.model.destroyed) {
      internal.motionManager.expressionManager?.resetExpression();
      binding.model.autoFocus = binding.autoFocus;
      binding.model.autoHitTest = binding.autoHitTest;
    }
    this.binding = null;
  }

  private isCurrentExpression(binding: BoundModel, generation: number): boolean {
    return this.binding === binding && !binding.model.destroyed && this.expressionGeneration === generation;
  }
}
