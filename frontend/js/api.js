// 向后端要东西只有这一处。失败抛 Error，message 是给作者看的话，status 是状态码（0 = 没连上）。
const WINDOW = crypto.randomUUID(); // 这个窗口的编号：后端转告别的窗口「书改过了」时，自己不用再听一遍

export const apiUrl = (path) => "/api" + path;

const fail = (message, status) => Object.assign(new Error(message), { status });

export async function api(method, path, body) {
  let reply;
  try {
    reply = await fetch(apiUrl(path), {
      method,
      headers: { "X-Window": WINDOW, ...(body !== undefined && { "Content-Type": "application/json" }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw fail("连不上本机的服务，请确认软件还开着。", 0);
  }
  const data = await reply.json().catch(() => ({}));
  // 填的格式不对时 detail 是一串英文的校验结果，不给作者看
  if (!reply.ok) throw fail(typeof data.detail === "string" ? data.detail : "填写的内容不符合要求。", reply.status);
  return data;
}

export const isOwnChange = (by) => by === WINDOW;
