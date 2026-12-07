// 后端的错误体是 {error: 异常类名, detail}；status 为 0 表示根本没连上服务器。
export class ApiError extends Error {
  constructor(message, { status, error = "", detail = "" }) {
    super(message);
    Object.assign(this, { status, error, detail });
  }
}

// 请求头里带上"现在开着哪个对话"，后端把这次操作记进那个对话。当前对话由对话 store 登记进来：这里反过来 import 它会成环
let sessionFor = () => "";
export const setChatSessionSource = (source) => {
  sessionFor = source;
};
export const requestHeaders = (path, body) => {
  const id = sessionFor(path);
  return { ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...(id ? { "X-Chat-Session": id } : {}) };
};

export async function api(method, path, body) {
  let res;
  try {
    res = await fetch("/api" + path, {
      method,
      headers: requestHeaders(path, body),
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("无法连接服务器", { status: 0, error: "NetworkError", detail: "请确认后端正在运行" });
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw toApiError(res.status, data);
  return data;
}

export function toApiError(status, data) {
  // 422 的 detail 是数组（Pydantic 校验错误），取第一条的说明
  const detail = (Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail) || "";
  const error = data.error || String(status);
  return new ApiError(`${error}: ${detail}`, { status, error, detail });
}

// 给人看的错误文字：后端的 detail 已经是中文说明，没有时才退回异常原文
export function errorText(e) {
  if (e instanceof ApiError && e.status === 0) return `${e.message}，${e.detail}`;
  return e.detail || e.message || "出错了";
}
