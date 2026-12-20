import { useEffect, useRef } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import type { useTtsSetupController } from "./useTtsSetupController";

type Controller = ReturnType<typeof useTtsSetupController>;

const BACKEND_LABELS: Record<string, string> = {
  cuda: "NVIDIA CUDA 显卡加速",
  directml: "Windows DirectML 显卡加速",
  vulkan: "Vulkan 显卡加速",
  metal: "Apple Metal 显卡加速",
  cpu: "处理器（CPU）"
};

/** 把内部推理引擎标识转换成用户可理解的中文名称。 */
export function formatTtsBackendLabel(backend: string | null | undefined): string {
  if (!backend) {
    return "默认";
  }
  return BACKEND_LABELS[backend.toLowerCase()] ?? backend;
}

/**
 * 把设备检测结果与用户选择分开展示，自动执行只读硬件探测并预填草稿，点击确认后才保存。
 *
 * Args:
 *   controller: 共享语音配置状态与操作。
 *   guided: 是否处于首次引导模式（仅突出检测结论，专业参数折叠到高级设置）。
 *   active: 当前面板是否处于展开可见状态，用于在展开后自动触发只读检测。
 *   onContinue: 保存成功后进入下一步；未提供时只保存当前配置。
 * Returns:
 *   自动检测、执行方式选择和模型目录设置区域。
 */
export function TtsExecutionPanel({ controller, guided = false, active = true, onContinue }: {
  controller: Controller;
  guided?: boolean;
  active?: boolean;
  onContinue?: () => void;
}): JSX.Element {
  const {
    capabilities,
    configuration,
    selection,
    configurationMatches,
    macDirectory,
    isAbsoluteDirectory,
    busy,
    probing,
    anyTaskRunning
  } = controller;
  const disabled = busy || anyTaskRunning;
  const selectionUnavailable = capabilities !== null && selection !== null && !controller.selectedBackendsAvailable;
  const autoProbedRef = useRef(false);

  useEffect(() => {
    autoProbedRef.current = false;
  }, [controller.reloadVersion]);

  useEffect(() => {
    // 硬件探测是只读检查，不会自动落盘；进入步骤或展开配置且尚无探测结果时自动运行一次，减少无意义手动点击。
    if (!active || autoProbedRef.current || capabilities !== null || busy || anyTaskRunning) {
      return;
    }
    if (guided && configuration?.confirmed) {
      return;
    }
    autoProbedRef.current = true;
    void controller.probe();
  }, [active, capabilities, configuration?.confirmed, guided, busy, anyTaskRunning, controller.probe]);

  useEffect(() => {
    // 探测完成后若草稿尚未选定，自动把检测建议填入草稿；真正保存仍由用户显式点击确认。
    if (capabilities && !selection) {
      controller.setSelection(capabilities.recommendation);
    }
  }, [capabilities, selection, controller.setSelection]);

  const directoryInvalid = controller.modelDirectory.trim().length > 0 && !isAbsoluteDirectory;
  const saveBlockedReason = (() => {
    if (anyTaskRunning) return "当前有语音或下载任务正在运行，请等待结束或取消后再修改。";
    if (directoryInvalid || controller.modelDirectory.trim().length === 0) {
      if (macDirectory) return "请输入以 / 开头的完整路径，且不能放在 NearMate 应用包内。";
      return "请输入完整的 Windows 绝对路径（例如 D:\\NearMate\\models），且不能放在 NearMate 安装目录内。";
    }
    if (selectionUnavailable) {
      return "上次选择的运行方式在本次检测中不可用，请点击「使用检测建议」或在高级设置中重新选择。";
    }
    if (!configurationMatches && capabilities === null) {
      return probing ? "正在自动检测你的电脑加速能力，请稍候…" : "需要完成电脑检测后才能保存新的运行方式或目录。";
    }
    return null;
  })();

  const canResetDraft = Boolean(configuration?.confirmed && !configurationMatches);

  const advanced = (
    <>
      {capabilities ? (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1.5 text-sm">
            <span className="block font-medium">ONNX 语音推理方式</span>
            <Select
              aria-label="ONNX 执行方式"
              disabled={disabled}
              onChange={(event) =>
                controller.setSelection({
                  onnx_provider: event.target.value as "cuda" | "directml" | "cpu",
                  llama_backend: selection?.llama_backend ?? capabilities.recommendation.llama_backend
                })
              }
              value={selection?.onnx_provider ?? ""}
            >
              <option value="" disabled>请选择</option>
              {capabilities.backends
                .filter((item) => item.kind === "onnx")
                .map((item) => (
                  <option key={item.backend} value={item.backend} disabled={!item.available}>
                    {formatTtsBackendLabel(item.backend)}{item.available ? "" : "（不可用）"}
                  </option>
                ))}
            </Select>
          </label>
          <label className="space-y-1.5 text-sm">
            <span className="block font-medium">语言模型推理方式（llama.cpp）</span>
            <Select
              aria-label="llama.cpp 执行方式"
              disabled={disabled}
              onChange={(event) =>
                controller.setSelection({
                  onnx_provider: selection?.onnx_provider ?? capabilities.recommendation.onnx_provider,
                  llama_backend: event.target.value as "cuda" | "vulkan" | "metal" | "cpu"
                })
              }
              value={selection?.llama_backend ?? ""}
            >
              <option value="" disabled>请选择</option>
              {capabilities.backends
                .filter((item) => item.kind === "llama")
                .map((item) => (
                  <option key={item.backend} value={item.backend} disabled={!item.available}>
                    {formatTtsBackendLabel(item.backend)}{item.available ? "" : "（不可用）"}
                  </option>
                ))}
            </Select>
          </label>
        </div>
      ) : null}
      {capabilities?.backends
        .filter((item) => !item.available)
        .map((item) => (
          <p key={`${item.kind}:${item.backend}`} className="text-xs text-muted-foreground">
            {item.kind === "onnx" ? "ONNX" : "llama.cpp"} · {formatTtsBackendLabel(item.backend)}：{item.reason ?? "检测未通过"}
          </p>
        ))}
      <label className="block space-y-1.5 text-sm">
        <span className="block font-medium">模型保存目录</span>
        <Input
          aria-label="模型保存目录"
          disabled={disabled}
          onChange={(event) => controller.setModelDirectory(event.target.value)}
          placeholder={macDirectory ? "/Users/name/Library/Application Support/NearMate/streamvox/ckpts" : "D:\\NearMate\\models"}
          value={controller.modelDirectory}
        />
      </label>
      {directoryInvalid ? (
        <p role="alert" className="text-xs font-medium text-destructive">
          {macDirectory ? "路径格式无效，请填写以 / 开头的完整路径。" : "路径格式无效：请填写完整的 Windows 绝对路径（如 D:\\NearMate\\models）。"}
        </p>
      ) : (
        <p className="text-xs text-muted-foreground">
          {macDirectory ? "请将模型保存在 NearMate 应用包以外的目录。" : "填写完整的 Windows 绝对路径，且不能放在 NearMate 安装目录内。"}更换目录或执行方式后，需要重新准备并试听语音。
        </p>
      )}
    </>
  );

  if (guided) {
    return (
      <section className="space-y-6" aria-label="检查电脑与保存位置">
        <div className="space-y-2">
          <h2 className="text-xl font-semibold">让语音适合这台电脑</h2>
          <p className="text-sm leading-6 text-muted-foreground">
            NearMate 会自动检查可用的显卡加速方式并预填建议。你可以直接使用推荐配置，不需要了解显卡或模型参数。
          </p>
        </div>
        <div className="rounded-xl border bg-muted/30 p-5">
          <p className="font-medium">
            {probing
              ? "正在检测这台电脑的加速能力…"
              : selection
                ? selection.llama_backend === "metal"
                  ? "将使用 Apple Metal 加速语音"
                  : selection.onnx_provider === "cpu" && selection.llama_backend === "cpu"
                  ? "将使用处理器（CPU）运行语音"
                  : `已选用显卡加速方案（${formatTtsBackendLabel(selection.onnx_provider)} / ${formatTtsBackendLabel(selection.llama_backend)}）`
                : "尚未完成电脑检测"}
          </p>
          <p className="mt-2 text-sm text-muted-foreground">
            {probing
              ? "检测不会下载模型或修改系统设置，通常几秒内完成。"
              : selection?.llama_backend === "metal"
                ? "支持加速的模型将使用 Mac 的图形处理器。其余模型使用 CPU。确认后可以准备音色并试听。"
                : selection
                ? "检测建议已填入草稿，点击下方按钮确认后才保存；下一步会实际准备并试听。"
                : "点击下方按钮检测这台电脑可用的显卡或处理器加速方式。"}
          </p>
          <div className="mt-4 flex flex-wrap gap-2">
            <Button variant="outline" disabled={disabled} onClick={() => void controller.probe()}>
              {probing ? "正在检测…" : busy ? "正在处理…" : capabilities || selection ? "重新检测电脑" : "检测我的电脑"}
            </Button>
            {capabilities && selection && (selection.onnx_provider !== capabilities.recommendation.onnx_provider || selection.llama_backend !== capabilities.recommendation.llama_backend) ? (
              <Button variant="outline" disabled={disabled} onClick={() => controller.setSelection(capabilities.recommendation)}>
                使用检测建议
              </Button>
            ) : null}
          </div>
          {selectionUnavailable ? (
            <p role="alert" className="mt-3 text-sm text-destructive">
              上次选择的运行方式在本次检测中不可用，请使用检测建议或在高级设置中重新选择。
            </p>
          ) : null}
        </div>
        <div className="space-y-2 text-sm">
          <p className="font-medium">模型会保存在这里</p>
          <p className="break-all rounded-lg bg-muted/50 p-3 text-muted-foreground">
            {controller.modelDirectory || "正在读取默认位置…"}
          </p>
          <p className="text-muted-foreground">
            已下载的模型可以直接复用。下一步会显示文件大小，空间不足时可以在下方更换保存位置。
          </p>
        </div>
        <details className="rounded-lg border p-4" open={directoryInvalid || selectionUnavailable || undefined}>
          <summary className="cursor-pointer text-sm font-medium">更改保存位置或高级运行设置</summary>
          <div className="mt-4 space-y-3">{advanced}</div>
        </details>
        {saveBlockedReason ? (
          <p className="text-xs text-muted-foreground" role="status">{saveBlockedReason}</p>
        ) : null}
        <div className="flex flex-wrap justify-end gap-2">
          {canResetDraft ? (
            <Button disabled={disabled} onClick={controller.resetConfigurationDraft} type="button" variant="outline">
              放弃修改
            </Button>
          ) : null}
          <Button
            disabled={disabled || selectionUnavailable || (!configurationMatches && !controller.canSaveConfiguration)}
            onClick={() => {
              if (configurationMatches) onContinue?.();
              else void controller.saveConfiguration().then((saved) => { if (saved) onContinue?.(); });
            }}
          >
            {busy ? "正在处理…" : configurationMatches ? "下一步：选择语音模型" : "使用此设置并继续"}
          </Button>
        </div>
      </section>
    );
  }

  return (
    <section className="space-y-3 rounded-md border p-4" aria-label="执行方式与模型目录">
      <h3 className="font-medium">运行方式与模型保存目录</h3>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="outline" disabled={disabled} onClick={() => void controller.probe()}>
          {probing ? "正在检测…" : "检测本机执行方式"}
        </Button>
        {capabilities && selection && (selection.onnx_provider !== capabilities.recommendation.onnx_provider || selection.llama_backend !== capabilities.recommendation.llama_backend) ? (
          <Button type="button" variant="outline" disabled={disabled} onClick={() => controller.setSelection(capabilities.recommendation)}>
            采用检测建议
          </Button>
        ) : null}
      </div>
      {capabilities ? (
        <p className="text-sm text-muted-foreground">
          检测建议：ONNX {formatTtsBackendLabel(capabilities.recommendation.onnx_provider)}，llama.cpp {formatTtsBackendLabel(capabilities.recommendation.llama_backend)}。
        </p>
      ) : (
        <p className="text-sm text-muted-foreground">
          {probing
            ? "正在自动检测本机加速能力…"
            : selection
              ? `当前已确认：ONNX ${formatTtsBackendLabel(selection.onnx_provider)}，llama.cpp ${formatTtsBackendLabel(selection.llama_backend)}。`
              : "检测只检查当前电脑，不会替你保存配置。"}
        </p>
      )}
      {advanced}
      {saveBlockedReason && !configurationMatches ? (
        <p className="text-xs text-warning" role="status">{saveBlockedReason}</p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2 pt-1">
        <Button
          type="button"
          disabled={!controller.canSaveConfiguration || configurationMatches}
          onClick={() => void controller.saveConfiguration()}
        >
          {busy && !probing ? "正在保存…" : configurationMatches ? "执行方式与目录已确认" : "确认执行方式与目录"}
        </Button>
        {canResetDraft ? (
          <Button disabled={disabled} onClick={controller.resetConfigurationDraft} type="button" variant="outline">
            放弃修改
          </Button>
        ) : null}
      </div>
    </section>
  );
}
