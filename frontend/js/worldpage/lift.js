import { nextTick } from "vue";
import { scaleOf } from "../ui/zoom.js";

// 「拿起来」和「放回去」：翻开的卡从小卡的位置长出来，放回时缩回去。
// getBoundingClientRect 是整页缩放以后的数，位移要除回去（见 ui/zoom.js）。
const still = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

function between(el, box) {
  const own = el.getBoundingClientRect();
  const k = scaleOf(el);
  return `translate(${(box.left - own.left) / k}px, ${(box.top - own.top) / k}px) scale(${box.width / own.width}, ${box.height / own.height})`;
}

export function liftFrom(el, box) {
  if (!el || !box?.width || still()) return;
  el.animate([{ transform: between(el, box), opacity: 0.55 }, { transform: "none", opacity: 1 }], { duration: 300, easing: "cubic-bezier(.2,.8,.2,1)" });
}

// 小卡已经不在眼前（换了一类、被搜索滤掉）就直接收起
export async function putBack(el, target) {
  if (!el || !target || still()) return;
  const box = target.getBoundingClientRect();
  if (!box.width) return;
  await el.animate([{ transform: "none", opacity: 1 }, { transform: between(el, box), opacity: 0.3 }], { duration: 200, easing: "ease-in", fill: "forwards" }).finished.catch(() => {});
}

// 刚落位、刚改过、刚跳过来的那张卡：滚到看得见，绿圈亮一下
export async function land(root, card) {
  await nextTick();
  const el = root?.querySelector(cardSelector(card));
  if (!el) return;
  el.scrollIntoView({ block: "nearest" });
  if (still()) return;
  el.animate([{ outline: "3px solid rgba(94, 139, 112, 0.9)", outlineOffset: "0px" }, { outline: "3px solid rgba(94, 139, 112, 0)", outlineOffset: "6px" }], { duration: 1100, easing: "ease-out" });
}
export const cardSelector = (card) => `[data-card="${CSS.escape(card)}"]`;

// 小窗贴着 anchor（一个矩形）放在 root 里：下面放不下翻到上面，再不行贴着边。返回排版像素
const GAP = 6;
export function placeNear(root, anchor, width, height) {
  const box = root.getBoundingClientRect();
  const k = scaleOf(root);
  const at = { left: (anchor.left - box.left) / k, top: (anchor.top - box.top) / k, bottom: (anchor.bottom - box.top) / k };
  const w = box.width / k;
  const h = box.height / k;
  const left = Math.max(GAP, Math.min(at.left, w - width - GAP));
  if (at.bottom + GAP + height <= h) return { left, top: at.bottom + GAP };
  if (at.top - GAP - height >= 0) return { left, top: at.top - GAP - height };
  return { left, top: Math.max(GAP, h - height - GAP) };
}
