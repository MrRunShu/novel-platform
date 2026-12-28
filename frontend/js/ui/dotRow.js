// 「一处改动一个点」那一排：数据变了以后，哪颗落下来、哪颗抬起消失。纯函数，画在 EditDots.js。

const STEP = 130; // 毫秒：连着来的几颗，一颗接一颗
const TURN = 45;

const enter = (kind, small) => (small ? "fade" : kind === "del" ? "hollow" : "drop");

/**
 * was 是现在画着的（旧到新），all 是全部的（新到旧），most 是最多画几颗，news 是刚改的几处的 id，small 是卡和输入框上的小标记，still 是不要动画。
 * 每颗：{ id, kind, state, sending, fx 用哪种动画, delay, turn 变浅等多久, leaving 正在消失 }。
 * 只是被新的挤出这一排的，直接不画，不算撤掉。
 */
export function nextDots(was, all, { most, news = [], small = false, still = false }) {
  const before = new Map(was.filter((d) => !d.leaving).map((d) => [d.id, d]));
  const fresh = new Set(still ? [] : news);
  let came = 0;
  const row = all.slice(0, most).reverse().map(({ id, kind, state, sending }, k) => {
    const old = before.get(id);
    const dot = { id, kind, state, sending, fx: "", delay: 0, turn: 0, leaving: false };
    if (!old) return fresh.has(id) ? { ...dot, fx: enter(kind, small), delay: came++ * STEP + (small ? 120 : 0) } : dot;
    if (old.state === state && old.sending === sending && old.kind === kind) return { ...old };
    if (sending) return { ...dot, delay: k * 110 };
    const justRead = !still && old.state === "unread" && state === "read";
    if (justRead) return small ? { ...dot, fx: "glow", delay: 80 + k * TURN } : { ...dot, turn: k * TURN };
    return dot;
  });
  if (still) return row;
  const here = new Set(all.map((x) => x.id));
  let gone = 0;
  was.forEach((d, i) => {
    if (here.has(d.id)) return;
    const after = was.slice(0, i).findLast((x) => row.some((y) => y.id === x.id));
    const at = after ? row.findIndex((y) => y.id === after.id) + 1 : 0;
    row.splice(at, 0, d.leaving ? d : { ...d, sending: false, fx: small ? "out" : "lift", delay: small ? gone++ * 25 : 0, leaving: true });
  });
  return row;
}
