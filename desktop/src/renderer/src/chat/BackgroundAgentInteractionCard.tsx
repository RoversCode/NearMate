import { useEffect, useRef, useState } from "react";
import { Check, CircleX, LoaderCircle, Send, ShieldAlert } from "lucide-react";
import type { BackgroundAgentInteractionAction } from "./backgroundAgentInteractionClient";
import type { ChatAgentInteraction, ChatAgentQuestion } from "./chatReducer";
import { useInlineConfirm } from "./useInlineConfirm";

export type InteractionQuestionDraft = {
  selectedAnswers: Record<string, string[]>;
  customAnswers: Record<string, string>;
};

const EMPTY_QUESTION_DRAFT: InteractionQuestionDraft = {
  selectedAnswers: {},
  customAnswers: {}
};

type BackgroundAgentInteractionCardProps = {
  interaction: ChatAgentInteraction;
  highlighted?: boolean;
  questionDraft?: InteractionQuestionDraft;
  inFlightSubmissionTexts?: ReadonlySet<string>;
  finalizedUserTexts?: ReadonlySet<string>;
  onQuestionDraftChange?(requestId: string, draft: InteractionQuestionDraft): void;
  onAnswer(answer: BackgroundAgentInteractionAction): Promise<void>;
};

type SubmittingAction = "allow" | "deny" | "submit" | "cancel" | null;

/**
 * 渲染后台智能体暂停时的权限审批或资料问题卡片。
 *
 * @param props 当前交互事实和提交回答的异步端口。
 * @returns 待处理表单或已经收口的只读状态卡。
 */
export function BackgroundAgentInteractionCard({
  interaction,
  highlighted = false,
  questionDraft,
  inFlightSubmissionTexts,
  finalizedUserTexts,
  onQuestionDraftChange,
  onAnswer
}: BackgroundAgentInteractionCardProps) {
  const [localDraft, setLocalDraft] = useState<InteractionQuestionDraft>(EMPTY_QUESTION_DRAFT);
  const [submittingAction, setSubmittingAction] = useState<SubmittingAction>(null);
  const [awaitingQuestionReceipt, setAwaitingQuestionReceipt] = useState<{
    action: "submit" | "cancel";
    messageText: string;
  } | null>(null);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const submittingRef = useRef(false);
  const trackedQueueSubmissionRef = useRef(false);
  const cancelConfirm = useInlineConfirm();
  const isSubmitting = submittingAction !== null || awaitingQuestionReceipt !== null;
  const activeDraft = questionDraft ?? localDraft;
  const selectedAnswers = activeDraft.selectedAnswers;
  const customAnswers = activeDraft.customAnswers;

  useEffect(() => {
    if (interaction.status !== "pending") {
      setAwaitingQuestionReceipt(null);
      trackedQueueSubmissionRef.current = false;
      return;
    }
    if (!awaitingQuestionReceipt || !inFlightSubmissionTexts) {
      return;
    }
    const hasInFlight = inFlightSubmissionTexts.has(awaitingQuestionReceipt.messageText);
    if (hasInFlight) {
      trackedQueueSubmissionRef.current = true;
      return;
    }
    // 曾进入待发队列但尚未派发为正式用户消息就离开活跃队列（如发送准备失败或用户手动删除了待发项），自动解锁允许重新提交。
    const wasFinalized = finalizedUserTexts?.has(awaitingQuestionReceipt.messageText) ?? false;
    if (trackedQueueSubmissionRef.current && !wasFinalized) {
      trackedQueueSubmissionRef.current = false;
      setAwaitingQuestionReceipt(null);
    }
  }, [awaitingQuestionReceipt, finalizedUserTexts, inFlightSubmissionTexts, interaction.status]);

  function updateDraft(updater: (current: InteractionQuestionDraft) => InteractionQuestionDraft): void {
    const nextDraft = updater(activeDraft);
    if (onQuestionDraftChange) {
      onQuestionDraftChange(interaction.requestId, nextDraft);
      return;
    }
    setLocalDraft(nextDraft);
  }

  async function submit(
    action: Exclude<SubmittingAction, null>,
    answer: BackgroundAgentInteractionAction
  ): Promise<void> {
    if (submittingRef.current || awaitingQuestionReceipt !== null) {
      return;
    }
    submittingRef.current = true;
    cancelConfirm.reset();
    setSubmittingAction(action);
    setSubmitError(null);
    try {
      await onAnswer(answer);
      // 资料问题走普通 submitText 预留队列，预约返回到后台真正消费之间存在环境采集与排队窗口；
      // 提交成功后保持锁定态直至交互卡状态推进，防止误双击塞入重复答案。
      if (answer.kind === "question" && (action === "submit" || action === "cancel")) {
        trackedQueueSubmissionRef.current = false;
        setAwaitingQuestionReceipt({
          action,
          messageText: answer.messageText.trim()
        });
      }
    } catch {
      setSubmitError("提交失败，请重试。");
    } finally {
      submittingRef.current = false;
      setSubmittingAction(null);
    }
  }

  if (interaction.status === "resolved") {
    const isPositiveOutcome = interaction.outcome === "allowed" || interaction.outcome === "answered";
    const OutcomeIcon = isPositiveOutcome ? Check : CircleX;
    return (
      <section
        className="chat-agent-interaction-card"
        data-status="resolved"
        data-outcome={isPositiveOutcome ? "positive" : "negative"}
        data-highlighted={highlighted ? "true" : undefined}
        data-background-interaction-id={interaction.requestId}
        tabIndex={-1}
      >
        <div className="chat-agent-interaction-title">
          <OutcomeIcon size={16} aria-hidden="true" />
          <strong>{resolvedInteractionLabel(interaction)}</strong>
        </div>
        <ResolvedInteractionSummary interaction={interaction} />
      </section>
    );
  }

  if (interaction.status === "processing") {
    return (
      <section
        className="chat-agent-interaction-card"
        data-status="processing"
        data-highlighted={highlighted ? "true" : undefined}
        data-background-interaction-id={interaction.requestId}
        tabIndex={-1}
      >
        <div className="chat-agent-interaction-title">
          <LoaderCircle size={16} className="chat-spin" aria-hidden="true" />
          <strong>正在处理你的决定</strong>
        </div>
      </section>
    );
  }

  if (interaction.kind === "permission") {
    const isCancelArmed = cancelConfirm.isArmed();
    return (
      <section
        className="chat-agent-interaction-card"
        data-kind="permission"
        data-highlighted={highlighted ? "true" : undefined}
        data-background-interaction-id={interaction.requestId}
        tabIndex={-1}
      >
        <div className="chat-agent-interaction-title">
          <ShieldAlert size={17} aria-hidden="true" />
          <strong>当前工作需要权限</strong>
        </div>
        <p>{interaction.actionSummary}</p>
        <PermissionDetails
          toolName={interaction.toolName}
          inputData={interaction.inputData}
        />
        <div className="chat-agent-interaction-actions">
          <button
            type="button"
            className={isCancelArmed ? "danger-confirm" : "secondary"}
            disabled={isSubmitting}
            onClick={() => {
              if (!isCancelArmed) {
                cancelConfirm.arm();
                return;
              }
              void submit("deny", {
                requestId: interaction.requestId,
                kind: "permission",
                outcome: "deny"
              });
            }}
          >
            {submittingAction === "deny"
              ? <LoaderCircle size={15} className="chat-spin" aria-hidden="true" />
              : <CircleX size={15} aria-hidden="true" />}
            {submittingAction === "deny"
              ? "取消中…"
              : isCancelArmed
                ? "确认取消任务"
                : "取消任务"}
          </button>
          <button
            type="button"
            disabled={isSubmitting}
            onClick={() => void submit("allow", {
              requestId: interaction.requestId,
              kind: "permission",
              outcome: "allow"
            })}
          >
            {submittingAction === "allow"
              ? <LoaderCircle size={15} className="chat-spin" aria-hidden="true" />
              : <Check size={15} aria-hidden="true" />}
            {submittingAction === "allow" ? "授权中…" : "授权本次任务"}
          </button>
        </div>
        {submitError ? <p className="chat-agent-interaction-error">{submitError}</p> : null}
      </section>
    );
  }

  const answers = buildQuestionAnswers(
    interaction.questions,
    selectedAnswers,
    customAnswers
  );
  const unansweredCount = interaction.questions.filter(
    question => !answers[question.question]
  ).length;
  const canSubmit = interaction.questions.length > 0 && unansweredCount === 0;
  const hasAnyDraftAnswer = Object.keys(answers).length > 0;
  const isCancelArmed = cancelConfirm.isArmed();

  return (
    <section
      className="chat-agent-interaction-card"
      data-kind="question"
      data-highlighted={highlighted ? "true" : undefined}
      data-background-interaction-id={interaction.requestId}
      tabIndex={-1}
    >
      <div className="chat-agent-interaction-title">
        <strong>当前工作需要补充信息</strong>
      </div>
      <div className="chat-agent-question-list">
        {interaction.questions.map(question => (
          <AgentQuestionField
            key={question.question}
            question={question}
            selected={selectedAnswers[question.question] ?? []}
            customAnswer={customAnswers[question.question] ?? ""}
            disabled={isSubmitting}
            onSelectedChange={selected => {
              updateDraft(current => ({
                ...current,
                selectedAnswers: {
                  ...current.selectedAnswers,
                  [question.question]: selected
                }
              }));
            }}
            onCustomAnswerChange={answer => {
              updateDraft(current => ({
                ...current,
                customAnswers: {
                  ...current.customAnswers,
                  [question.question]: answer
                }
              }));
            }}
          />
        ))}
      </div>
      <div className="chat-agent-interaction-actions">
        {unansweredCount > 0 ? (
          <span className="chat-agent-question-hint">还有 {unansweredCount} 题未填写</span>
        ) : null}
        <button
          type="button"
          className={isCancelArmed ? "danger-confirm" : "secondary"}
          disabled={isSubmitting}
          title={hasAnyDraftAnswer ? "将放弃已填写内容并终止当前工作" : undefined}
          onClick={() => {
            if (!isCancelArmed) {
              cancelConfirm.arm();
              return;
            }
            void submit("cancel", {
              requestId: interaction.requestId,
              kind: "question",
              messageText: "取消当前这项工作。"
            });
          }}
        >
          {submittingAction === "cancel" || awaitingQuestionReceipt?.action === "cancel"
            ? <LoaderCircle size={15} className="chat-spin" aria-hidden="true" />
            : <CircleX size={15} aria-hidden="true" />}
          {submittingAction === "cancel" || awaitingQuestionReceipt?.action === "cancel"
            ? "取消中…"
            : isCancelArmed
              ? "确认取消任务"
              : "取消任务"}
        </button>
        <button
          type="button"
          disabled={isSubmitting || !canSubmit}
          title={unansweredCount > 0 ? `请先完成剩余 ${unansweredCount} 个问题` : undefined}
          onClick={() => void submit("submit", {
            requestId: interaction.requestId,
            kind: "question",
            messageText: buildQuestionResponseText(interaction.questions, answers)
          })}
        >
          {submittingAction === "submit" || awaitingQuestionReceipt?.action === "submit"
            ? <LoaderCircle size={15} className="chat-spin" aria-hidden="true" />
            : <Send size={15} aria-hidden="true" />}
          {submittingAction === "submit"
            ? "提交中…"
            : awaitingQuestionReceipt?.action === "submit"
              ? "已提交，等待后台接收…"
              : "提交回答"}
        </button>
      </div>
      {submitError ? <p className="chat-agent-interaction-error">{submitError}</p> : null}
    </section>
  );
}

/**
 * 把资料卡答案变成一条人能直接读懂的正常用户消息。
 *
 * @param questions 当前卡片按原顺序展示的问题。
 * @param answers 问题原文到用户答案的完整映射。
 * @returns 可直接交给普通 submitText 链路的补充回答。
 */
function buildQuestionResponseText(
  questions: ChatAgentQuestion[],
  answers: Record<string, string>
): string {
  const answerLines = questions.map(
    question => `- ${question.question}：${answers[question.question]}`
  );
  return ["我对当前工作的补充回答：", ...answerLines].join("\n");
}

type AgentQuestionFieldProps = {
  question: ChatAgentQuestion;
  selected: string[];
  customAnswer: string;
  disabled: boolean;
  onSelectedChange(selected: string[]): void;
  onCustomAnswerChange(answer: string): void;
};

/**
 * 渲染一个问题的单选、多选和自由输入控件。
 *
 * @param props 问题定义、当前草稿和变更回调。
 * @returns 不负责网络提交的受控问题字段。
 */
function AgentQuestionField({
  question,
  selected,
  customAnswer,
  disabled,
  onSelectedChange,
  onCustomAnswerChange
}: AgentQuestionFieldProps) {
  function toggleOption(label: string): void {
    if (question.multiSelect) {
      onSelectedChange(
        selected.includes(label)
          ? selected.filter(value => value !== label)
          : [...selected, label]
      );
      return;
    }
    onSelectedChange([label]);
  }

  return (
    <fieldset className="chat-agent-question-field">
      <legend>
        {question.header ? <span>{question.header}</span> : null}
        {question.question}
      </legend>
      {question.options.length > 0 ? (
        <div className="chat-agent-question-options">
          {question.options.map(option => {
            const isChecked = selected.includes(option.label);
            return (
              <label key={option.label}>
                <input
                  type={question.multiSelect ? "checkbox" : "radio"}
                  name={`question-${question.question}`}
                  checked={isChecked}
                  disabled={disabled}
                  onChange={() => toggleOption(option.label)}
                  onClick={event => {
                    // 单选允许再次点击取消，避免用户误点选项后被迫与下方自定义说明拼接。
                    if (!question.multiSelect && isChecked) {
                      event.preventDefault();
                      onSelectedChange([]);
                    }
                  }}
                />
                <span>
                  <strong>{option.label}</strong>
                  {option.description ? <small>{option.description}</small> : null}
                </span>
              </label>
            );
          })}
        </div>
      ) : null}
      <input
        className="chat-agent-question-custom-input"
        type="text"
        value={customAnswer}
        disabled={disabled}
        placeholder={question.options.length > 0 ? "补充说明（可选）" : "请输入回答"}
        aria-label={`${question.question}的回答`}
        onChange={event => onCustomAnswerChange(event.target.value)}
      />
    </fieldset>
  );
}

/**
 * 汇总选项和自由输入，生成 Claude SDK 需要的问题到答案映射。
 *
 * @param questions 当前卡片的问题定义。
 * @param selectedAnswers 每道题选中的标签。
 * @param customAnswers 每道题的自由输入。
 * @returns 去掉空值后的问题正文到答案映射。
 */
function buildQuestionAnswers(
  questions: ChatAgentQuestion[],
  selectedAnswers: Record<string, string[]>,
  customAnswers: Record<string, string>
): Record<string, string> {
  return Object.fromEntries(questions.flatMap(question => {
    const values = [
      ...(selectedAnswers[question.question] ?? []),
      customAnswers[question.question]?.trim() ?? ""
    ].filter(Boolean);
    return values.length > 0 ? [[question.question, values.join(", ")]] : [];
  }));
}

/**
 * 生成交互卡收口后的稳定短文案。
 *
 * @param interaction 已收到 resolved 事件的交互事实。
 * @returns 面向用户的只读状态说明。
 */
function resolvedInteractionLabel(interaction: ChatAgentInteraction): string {
  return {
    allowed: "本次任务已授权",
    denied: "已取消这项任务",
    answered: "已提交补充信息",
    cancelled: "已取消这项请求"
  }[interaction.outcome ?? "cancelled"];
}

/**
 * 折叠展示 Backend 已截取的工具名和输入，避免默认暴露冗长技术细节。
 *
 * @param props 权限请求携带的工具名和 JSON 友好输入。
 * @returns 默认关闭、可由用户主动展开的只读详情。
 */
function PermissionDetails({
  toolName,
  inputData
}: {
  toolName: string;
  inputData: Record<string, unknown>;
}) {
  const preview = JSON.stringify(inputData, null, 2);
  return (
    <details className="chat-agent-permission-details">
      <summary>查看操作详情</summary>
      <p>工具：{toolName || "受控工具"}</p>
      {preview && preview !== "{}"
        ? <pre className="chat-agent-permission-preview">{preview}</pre>
        : null}
    </details>
  );
}

/**
 * 在收口卡片中保留默认折叠的原请求摘要，便于用户回看曾批准或取消的内容。
 *
 * Args:
 *   interaction: 已收口的权限或资料问题交互。
 *
 * Returns:
 *   有摘要内容时返回折叠详情，否则返回 null。
 */
function ResolvedInteractionSummary({ interaction }: { interaction: ChatAgentInteraction }) {
  if (interaction.kind === "permission") {
    return (
      <details className="chat-agent-permission-details">
        <summary>查看原申请</summary>
        <p>{interaction.actionSummary}</p>
      </details>
    );
  }
  if (interaction.questions.length === 0) {
    return null;
  }
  return (
    <details className="chat-agent-permission-details">
      <summary>查看原问题</summary>
      <ul className="chat-agent-resolved-questions">
        {interaction.questions.map(question => (
          <li key={question.question}>{question.question}</li>
        ))}
      </ul>
    </details>
  );
}
