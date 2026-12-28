// 向后端要东西只有这一处。失败抛 Error，message 是给作者看的话，status 是状态码（0 = 没连上）。
const WINDOW = crypto.randomUUID(); // 这个窗口的编号：后端转告别的窗口「书改过了」时，自己不用再听一遍

// 正开着哪个对话：页面上请 AI 干的事记在它头上，退回时跟着退
let session = "";
export const inSession = (id) => (session = id);

export const apiUrl = (path) => "/api" + path;

const fail = (message, status) => Object.assign(new Error(message), { status });

// body 是 FormData 时照表单发（带文件），别的发 JSON
async function ask(method, path, body, signal) {
  const isForm = body instanceof FormData;
  let reply;
  try {
    reply = await fetch(apiUrl(path), {
      method,
      signal,
      headers: { "X-Window": WINDOW, ...(session && { "X-Chat-Session": session }), ...(body !== undefined && !isForm && { "Content-Type": "application/json" }) },
      body: body === undefined || isForm ? body : JSON.stringify(body),
    });
  } catch {
    throw fail("连不上本机的服务，请确认软件还开着。", 0);
  }
  if (reply.ok) return reply;
  const { detail } = await reply.json().catch(() => ({}));
  // 填的格式不对时 detail 是一串英文的校验结果，不给作者看
  throw fail(typeof detail === "string" ? detail : "填写的内容不符合要求。", reply.status);
}

export const api = async (method, path, body) => (await ask(method, path, body)).json().catch(() => ({}));

/**
 * 发一句话，回复一件一件地来。后端收下了才返回；返回的是 [事件名, 内容] 的异步序列，没有可说的（204）是 null。
 * 中途断了就到头，不抛错：有没有说完，看最后来的是不是 done、error。
 */
export async function apiStream(path, body, signal) {
  const reply = await ask("POST", path, body, signal);
  if (reply.status === 204) return null;
  return events(reply.body.pipeThrough(new TextDecoderStream()).getReader());
}

async function* events(reader) {
  let kept = "";
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      const blocks = (kept + value).split(/\r?\n\r?\n/);
      kept = blocks.pop();
      for (const block of blocks) {
        const lines = block.split(/\r?\n/);
        const name = lines.find((l) => l.startsWith("event:"));
        const data = lines.filter((l) => l.startsWith("data:")).map((l) => l.slice(5));
        if (name && data.length) yield [name.slice(6).trim(), JSON.parse(data.join("\n"))];
      }
    }
  } catch {
    // 断了，或者不听了
  }
}

export const isOwnChange = (by) => by === WINDOW;
