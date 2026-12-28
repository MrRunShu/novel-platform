// 作者在左边页面上改过的几处（后端 GET /edits）→ 页面要的样子。顶框、卡、输入框三处的数都从这里来。纯函数。

const SENT_MOST = 30; // 一句话最多带这么多处，和后端一样

export const isUnread = (x) => !x.read && !x.direct;
// 随这句话发出去的是哪几处
export const sentOf = (data) => new Set((data?.items || []).filter(isUnread).slice(0, SENT_MOST).map((x) => x.id));

/**
 * source 是 { data, error }（见 resource.js），sent 是正在回的那句话带走的几处。返回：
 *   ready 读出来了没有｜error｜total 全部几处｜unread AI 还没读的几处｜cut 太多，清单里只有最近的
 *   items 新到旧，每处多 state：unread｜read｜direct（直接改好，不用告诉 AI），和 sending（AI 正在读它）
 *   last 最近一次一起被读的那几处｜reading 没读的全都在读了
 */
export function toEdits({ data, error }, sent = new Set()) {
  const items = (data?.items || []).map((x) => {
    const state = x.direct ? "direct" : x.read ? "read" : "unread";
    return { ...x, state, sending: state === "unread" && sent.has(x.id) };
  });
  const last = new Set(data?.last_batch || []);
  const { unread = 0, total = 0 } = data || {};
  const waiting = items.filter((x) => x.state === "unread");
  return {
    ready: !!data, error: data ? "" : error || "", total, unread, cut: total > items.length, items,
    last: items.filter((x) => last.has(x.id)),
    reading: unread > 0 && waiting.length === unread && waiting.every((x) => x.sending),
  };
}

// 刚改的是哪几处：排在最前、以前没见过的，或者同一处又改了一次的。中间冒出来的是重做回来的、别处撤掉后补上来的旧的，不算
export function freshOf(was, now) {
  const seen = new Map(was.map((x) => [x.id, x.changes.length]));
  const old = now.findIndex((x) => seen.get(x.id) >= x.changes.length);
  return old < 0 ? now : now.slice(0, old);
}
