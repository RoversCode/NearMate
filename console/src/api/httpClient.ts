/** 保留 HTTP 状态码、后端 detail 和可选错误码/可重试标记，方便页面做可恢复处理。 */
export class HttpApiError extends Error {
  readonly status: number;
  readonly detail: string;
  readonly code: string | null;
  readonly retryable: boolean;

  constructor(
    status: number,
    detail: string,
    message: string,
    options?: { code?: string | null; retryable?: boolean }
  ) {
    super(message);
    this.name = "HttpApiError";
    this.status = status;
    this.detail = detail;
    this.code = options?.code ?? null;
    this.retryable = options?.retryable ?? false;
  }
}

/**
 * 读取控制台 JSON 接口并统一处理 HTTP 错误。
 *
 * Args:
 *   baseUrl: 控制面根地址。
 *   path: 接口路径。
 *   errorLabel: 面向用户的中文错误前缀。
 *
 * Returns:
 *   调用方指定的 JSON 类型。
 */
export async function fetchJson<T>(baseUrl: string, path: string, errorLabel: string): Promise<T> {
  return fetchJsonWithInit<T>(baseUrl, path, undefined, errorLabel);
}

/**
 * 判断异常是否属于浏览器原生网络层断连错误（如英文 Failed to fetch / Load failed）。
 *
 * Args:
 *   error: fetch() 抛出的原始异常。
 *
 * Returns:
 *   true 表示应替换为统一中文断连提示；false 表示保留原错误消息。
 */
function isBrowserNetworkError(error: unknown): boolean {
  if (!(error instanceof Error)) {
    return true;
  }
  const message = error.message.trim();
  if (message.length === 0) {
    return true;
  }
  if (
    /^(failed to fetch|load failed|networkerror|network request failed|fetch failed|the internet connection appears to be offline)/i.test(
      message
    )
  ) {
    return true;
  }
  // 排除调用方参数构造错误（如非法 URL 或非法请求头），避免误报为本地服务未启动。
  if (/invalid url|failed to parse url|failed to construct|invalid header|invalid value/i.test(message)) {
    return false;
  }
  // 仅对不含中文的浏览器原生 TypeError 兜底转译，避免误吞调用方已构造好的中文提示。
  return error instanceof TypeError && !/[\u4e00-\u9fff]/.test(message);
}

/**
 * 将浏览器原生网络层异常转换为中文服务连接提示，同时保留 AbortError 与已有中文错误。
 *
 * Args:
 *   error: fetch() 抛出的原始异常。
 *   errorLabel: 面向用户的中文错误前缀。
 *
 * Returns:
 *   可直接向上抛出的错误对象。
 */
export function normalizeFetchError(error: unknown, errorLabel: string): unknown {
  // 保留主动取消信号，避免把组件卸载或切换时的正常 abort 误报为服务断连。
  if ((error instanceof DOMException || error instanceof Error) && error.name === "AbortError") {
    return error;
  }
  if (isBrowserNetworkError(error)) {
    return new Error(`${errorLabel}：无法连接到 NearMate 本地服务，请确认服务正在运行后重试`);
  }
  return error;
}

/**
 * 读取控制台 JSON 接口并允许传入 fetch init。
 *
 * Args:
 *   baseUrl: 控制面根地址。
 *   path: 接口路径。
 *   init: 可选请求配置。
 *   errorLabel: 面向用户的中文错误前缀。
 *
 * Returns:
 *   调用方指定的 JSON 类型。
 */
export async function fetchJsonWithInit<T>(
  baseUrl: string,
  path: string,
  init: RequestInit | undefined,
  errorLabel: string
): Promise<T> {
  const normalizedBaseUrl = baseUrl.replace(/\/$/, "");

  // 所有控制台接口均为同源请求；统一拼接能避免每个页面重复处理尾随斜杠。
  const requestUrl = `${normalizedBaseUrl}${path}`;
  let response: Response;
  try {
    response = init === undefined ? await fetch(requestUrl) : await fetch(requestUrl, init);
  } catch (error) {
    throw normalizeFetchError(error, errorLabel);
  }

  // 后端不可用或路由缺失时立即失败，避免控制台误把异常当作“暂无记录”。
  if (!response.ok) {
    const parsed = await readHttpErrorInfo(response);
    throw new HttpApiError(response.status, parsed.detail, `${errorLabel}：${parsed.detail}`, {
      code: parsed.code,
      retryable: parsed.retryable
    });
  }

  return (await response.json()) as T;
}

/**
 * 发送 JSON POST 请求并解析 JSON 响应。
 *
 * Args:
 *   baseUrl: 控制面根地址。
 *   path: 接口路径。
 *   payload: JSON 请求体。
 *   errorLabel: 面向用户的中文错误前缀。
 *
 * Returns:
 *   响应 JSON。
 */
export async function postJson<T>(baseUrl: string, path: string, payload: object, errorLabel: string): Promise<T> {
  return fetchJsonWithInit<T>(
    baseUrl,
    path,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify(payload)
    },
    errorLabel
  );
}

/**
 * 发送 JSON PUT 请求并解析 JSON 响应。
 *
 * Args:
 *   baseUrl: 控制面根地址。
 *   path: 接口路径。
 *   payload: JSON 请求体。
 *   errorLabel: 面向用户的中文错误前缀。
 *
 * Returns:
 *   响应 JSON。
 */
export async function putJson<T>(baseUrl: string, path: string, payload: object, errorLabel: string): Promise<T> {
  return fetchJsonWithInit<T>(
    baseUrl,
    path,
    {
      method: "PUT",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify(payload)
    },
    errorLabel
  );
}

/**
 * 发送 JSON PATCH 请求并解析 JSON 响应。
 *
 * Args:
 *   baseUrl: 控制面根地址。
 *   path: 接口路径。
 *   payload: JSON 请求体。
 *   errorLabel: 面向用户的中文错误前缀。
 *
 * Returns:
 *   响应 JSON。
 */
export async function patchJson<T>(baseUrl: string, path: string, payload: object, errorLabel: string): Promise<T> {
  return fetchJsonWithInit<T>(
    baseUrl,
    path,
    {
      method: "PATCH",
      headers: {
        "Content-Type": "application/json"
      },
      body: JSON.stringify(payload)
    },
    errorLabel
  );
}

/**
 * 发送 DELETE 请求并解析 JSON 响应。
 *
 * Args:
 *   baseUrl: 控制面根地址。
 *   path: 接口路径。
 *   errorLabel: 面向用户的中文错误前缀。
 *
 * Returns:
 *   响应 JSON。
 */
export async function deleteJson<T>(baseUrl: string, path: string, errorLabel: string): Promise<T> {
  return fetchJsonWithInit<T>(
    baseUrl,
    path,
    {
      method: "DELETE"
    },
    errorLabel
  );
}

/**
 * 读取 HTTP 错误响应中的后端 detail。
 *
 * Args:
 *   response: 非 2xx 的 fetch 响应。
 *
 * Returns:
 *   优先返回 FastAPI JSON detail，否则回退到 HTTP 状态码。
 */
export async function readHttpErrorDetail(response: Response): Promise<string> {
  return (await readHttpErrorInfo(response)).detail;
}

type ParsedHttpErrorInfo = {
  detail: string;
  code: string | null;
  retryable: boolean;
};

async function readHttpErrorInfo(response: Response): Promise<ParsedHttpErrorInfo> {
  const fallbackMessage = `HTTP ${response.status}`;
  const contentType = response.headers.get("Content-Type") ?? response.headers.get("content-type") ?? "";
  if (!contentType.toLowerCase().includes("application/json")) {
    return { detail: fallbackMessage, code: null, retryable: false };
  }

  try {
    const payload: unknown = await response.json();
    const detail = extractHttpErrorDetail(payload);
    const meta = extractHttpErrorMeta(payload);
    return {
      detail: detail ?? fallbackMessage,
      code: meta.code,
      retryable: meta.retryable
    };
  } catch {
    return { detail: fallbackMessage, code: null, retryable: false };
  }
}

function extractHttpErrorMeta(payload: unknown): { code: string | null; retryable: boolean } {
  if (payload === null || typeof payload !== "object" || Array.isArray(payload)) {
    return { code: null, retryable: false };
  }
  const record = payload as Record<string, unknown>;
  const nested = record.detail !== null && typeof record.detail === "object" && !Array.isArray(record.detail)
    ? (record.detail as Record<string, unknown>)
    : null;
  const code = typeof nested?.code === "string" && nested.code.trim()
    ? nested.code.trim()
    : typeof record.code === "string" && record.code.trim()
      ? record.code.trim()
      : null;
  const retryable = nested?.retryable === true || record.retryable === true;
  return { code, retryable };
}

/**
 * 把 FastAPI 常见的字符串、对象和校验错误数组压缩成一条可读提示。
 *
 * Args:
 *   payload: 已解析的错误响应 JSON。
 *
 * Returns:
 *   可直接展示的错误详情；无法识别时返回 null。
 */
function extractHttpErrorDetail(payload: unknown): string | null {
  if (payload === null || typeof payload !== "object") {
    return typeof payload === "string" && payload.trim() ? payload.trim() : null;
  }

  if (Array.isArray(payload)) {
    return formatValidationErrors(payload);
  }

  const record = payload as Record<string, unknown>;
  const detail = record.detail;
  if (typeof detail === "string" && detail.trim()) {
    return detail.trim();
  }
  if (detail !== null && typeof detail === "object") {
    if (Array.isArray(detail)) {
      return formatValidationErrors(detail);
    }
    const detailRecord = detail as Record<string, unknown>;
    const message = detailRecord.message;
    if (typeof message === "string" && message.trim()) {
      return message.trim();
    }
    if (Array.isArray(detailRecord.errors)) {
      const detailErrors = detailRecord.errors.filter(
        (item): item is string => typeof item === "string" && item.trim().length > 0
      );
      if (detailErrors.length > 0) {
        return detailErrors.join("；");
      }
      // 兼容 detail.errors 为结构化 { loc, msg } 对象数组且未携带顶层 message 的错误响应。
      const structuredErrors = formatValidationErrors(detailRecord.errors);
      if (structuredErrors !== null) {
        return structuredErrors;
      }
    }
    const code = detailRecord.code;
    if (typeof code === "string" && code.trim()) {
      // 版本冲突响应通常没有 message，但 code 足以帮助用户判断下一步。
      if (code === "settings_revision_conflict") {
        const expectedRevision = formatErrorValue(detailRecord.expected_revision);
        const actualRevision = formatErrorValue(detailRecord.actual_revision);
        if (expectedRevision !== null && actualRevision !== null) {
          return `设置已被其他操作更新（当前版本 ${actualRevision}，提交版本 ${expectedRevision}），请刷新后重试`;
        }
        return "设置已被其他操作更新，请刷新后重试";
      }
      return code.trim();
    }
  }

  const message = record.message;
  return typeof message === "string" && message.trim() ? message.trim() : null;
}

/** 将 FastAPI 422 的 detail 数组转换为字段和原因组成的短句。 */
function formatValidationErrors(errors: unknown[]): string | null {
  const messages = errors.flatMap((error) => {
    if (error === null || typeof error !== "object" || Array.isArray(error)) {
      return [];
    }
    const record = error as Record<string, unknown>;
    const message = typeof record.msg === "string" ? record.msg.trim() : "";
    if (!message) {
      return [];
    }
    const location = Array.isArray(record.loc)
      ? record.loc.filter((part): part is string | number => typeof part === "string" || typeof part === "number").join(".")
      : "";
    return [location ? `${location}: ${message}` : message];
  });
  return messages.length > 0 ? messages.join("；") : null;
}

function formatErrorValue(value: unknown): string | null {
  if (typeof value === "number" && Number.isFinite(value)) {
    return String(value);
  }
  if (typeof value === "string" && value.trim()) {
    return value.trim();
  }
  return null;
}
