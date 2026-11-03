// 后端的错误体是 {error: 异常类名, detail}；status 为 0 表示根本没连上服务器。
class ApiError extends Error {
  constructor(message, { status, error = "", detail = "" }) {
    super(message);
    Object.assign(this, { status, error, detail });
  }
}

// 小说下的接口路径：id 统一在这里转义
export const novelPath = (id, rest = "") => `/novels/${encodeURIComponent(id)}${rest}`;

export async function api(method, path, body) {
  let res;
  try {
    res = await fetch("/api" + path, {
      method,
      headers: body === undefined ? {} : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new ApiError("无法连接服务器", { status: 0, error: "NetworkError", detail: "请确认后端正在运行" });
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    // 422 的 detail 是数组（Pydantic 校验错误），取第一条的说明
    const detail = (Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail) || "";
    const error = data.error || String(res.status);
    throw new ApiError(`${error}: ${detail}`, { status: res.status, error, detail });
  }
  return data;
}
