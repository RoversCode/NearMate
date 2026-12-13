import * as React from "react";
import { Eye, EyeOff } from "lucide-react";

import { cn } from "@/lib/utils";
import { Input } from "./input";

export type PasswordInputProps = Omit<React.InputHTMLAttributes<HTMLInputElement>, "type"> & {
  /** 显示明文按钮的可访问标签。 */
  showLabel?: string;
  /** 隐藏明文按钮的可访问标签。 */
  hideLabel?: string;
};

/**
 * 检测当前浏览器是否支持 `-webkit-text-security: disc` 圆点遮罩样式。
 *
 * Returns:
 *   Edge、Chrome、Electron、Safari 等支持该属性的环境返回 true；Firefox 或 jsdom 返回 false。
 */
function browserSupportsTextSecurity(): boolean {
  return (
    typeof CSS !== "undefined" &&
    typeof CSS.supports === "function" &&
    CSS.supports("-webkit-text-security", "disc")
  );
}

/**
 * 带显示/隐藏明文切换的密钥输入框，方便粘贴后核对内容且不暴露已保存密钥。
 * 在支持 `-webkit-text-security: disc` 的浏览器中使用 `type="text"` 配合 CSS 圆点遮罩，
 * 从根源上阻断 Chromium/Edge 密码管理器将 API Key 表单识别为网站登录框而静默自动填充。
 *
 * Args:
 *   showLabel: 切换为明文时的按钮无障碍标签。
 *   hideLabel: 切换回掩码时的按钮无障碍标签。
 *   className: 附加到输入框的样式类。
 *   disabled: 禁用时同时禁用显隐按钮。
 *
 * Returns:
 *   右侧附带显隐切换图标按钮的单行输入框。
 */
export const PasswordInput = React.forwardRef<HTMLInputElement, PasswordInputProps>(
  (
    {
      autoCapitalize,
      autoComplete,
      autoCorrect,
      className,
      disabled,
      spellCheck,
      showLabel = "显示密钥",
      hideLabel = "隐藏密钥",
      ...props
    },
    ref
  ) => {
    const [visible, setVisible] = React.useState(false);
    const supportsTextSecurity = browserSupportsTextSecurity();
    const isMasked = !visible;
    // 支持 CSS 圆点遮罩时彻底不再渲染原生 password 类型；回退环境改用 new-password 避免被忽略的 off。
    const resolvedType = supportsTextSecurity ? "text" : visible ? "text" : "password";
    const resolvedAutoComplete = autoComplete ?? (supportsTextSecurity ? "off" : "new-password");

    return (
      <div className="relative">
        <Input
          data-1p-ignore="true"
          data-bwignore="true"
          data-form-type="other"
          data-lpignore="true"
          {...props}
          autoCapitalize={autoCapitalize ?? "off"}
          autoComplete={resolvedAutoComplete}
          autoCorrect={autoCorrect ?? "off"}
          className={cn("pr-9", supportsTextSecurity && isMasked && "secret-input-masked", className)}
          data-masked={isMasked ? "true" : "false"}
          disabled={disabled}
          ref={ref}
          spellCheck={spellCheck ?? false}
          type={resolvedType}
        />
        <button
          aria-label={visible ? hideLabel : showLabel}
          aria-pressed={visible}
          className="absolute right-1.5 top-1/2 flex size-7 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-40"
          disabled={disabled}
          onClick={() => setVisible((current) => !current)}
          type="button"
        >
          {visible ? <EyeOff aria-hidden="true" className="size-4" /> : <Eye aria-hidden="true" className="size-4" />}
        </button>
      </div>
    );
  }
);
PasswordInput.displayName = "PasswordInput";
