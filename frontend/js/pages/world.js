// 世界观补完：按服务器上的暂停种类分派页面。所有回复走同一个 send（等待、出错都在 view.run 里处理）。
import { api, novelPath } from "../api.js";
import { questionSpec } from "./question.js";
import { reviewSpec } from "./review.js";
import { editSpec } from "./edit.js";
import { finalSpec } from "./final.js";
import { errorSpec } from "./error.js";
import { startSpec, doneSpec } from "./start.js";

const KINDS = { question: questionSpec, step_review: reviewSpec, step_edit: editSpec, final: finalSpec, error: errorSpec };

export async function worldPage({ id, view }) {
  const base = novelPath(id, "/worldbuild");

  function show(r) {
    if (r.done) return view.set(doneSpec(id));
    if (!r.pending) return view.set(startSpec((body) => call("POST", "/start", body)));
    const page = KINDS[r.kind];
    if (!page) throw new Error(`未知的暂停类型：${r.kind}`);
    view.set(page(r, send));
  }
  // 4xx：重发同样的请求没有意义，只说明原因、留在当前页。其余错误的重试先 GET /pending 与后端对齐，不重放原回复。
  const call = (method, path, body) =>
    view.run(() => api(method, base + path, body), show, {
      wait: method === "POST",
      canRetry: (e) => !(e.status >= 400 && e.status < 500),
      onRetry: () => call("GET", "/pending"),
    });
  const send = (reply) => call("POST", "/reply", reply);

  await call("GET", "/pending");
}
