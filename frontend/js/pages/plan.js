// 章节规划：按服务器上的暂停种类分派页面，结构同 world.js。所有回复走同一个 send。
import { api, novelPath } from "../api.js";
import { planQuestionSpec } from "./plan_question.js";
import { planReviewSpec } from "./plan_review.js";
import { planErrorSpec } from "./plan_error.js";

const KINDS = { question: planQuestionSpec, review: planReviewSpec, error: planErrorSpec };

export async function planPage({ id, view, go }) {
  const base = novelPath(id, "/plan");
  const board = `#/n/${id}/plan/board`;

  // 同一条请求里把后面要用的数据一起取回：
  // 卷纲同意后紧接着开始做故事卡（概念图 11 的「同意，开始做故事卡」），故事卡问题卡的右栏要整卷数据。
  // 放在 fetcher 里，是为了任何一步失败都走统一的错误显示，不会停在半个状态。
  async function fetchStep(method, path, body) {
    let r = await api(method, base + path, body);
    if (r.done && !r.discarded && r.target === "outline") r = await api("POST", base + "/start", { target: "card", idea: "" });
    const plan = r.pending && r.kind === "question" && r.target === "card" ? await api("GET", novelPath(id, "/plan")) : null;
    return { r, plan };
  }

  function show({ r, plan }) {
    if (r.done) return go(board); // 放弃、故事卡完成都回整卷一览
    if (!r.pending) return go(board); // 没有进行中的流程，生成入口在整卷一览
    const page = KINDS[r.kind];
    if (!page) throw new Error(`未知的暂停类型：${r.kind}`);
    view.set(page(r, send, plan && { ...plan, id, writeInstead }));
  }

  // 4xx：重发同样的请求没有意义，只说明原因、留在当前页。其余错误的重试先 GET /pending 与后端对齐，不重放原回复。
  const opts = (method) => ({
    wait: method === "POST",
    canRetry: (e) => !(e.status >= 400 && e.status < 500),
    onRetry: () => call("GET", "/pending"),
  });
  const call = (method, path, body) => view.run(() => fetchStep(method, path, body), show, opts(method));
  const send = (reply) => call("POST", "/reply", reply);

  // 「我自己写这张卡」：放弃当前讨论后去手写页。不能走 show（放弃的结果会被它送去整卷一览）。
  const writeInstead = () =>
    view.run(() => api("POST", base + "/reply", { action: "discard" }), () => go(`#/n/${id}/plan/write`), opts("POST"));

  await call("GET", "/pending");
}
