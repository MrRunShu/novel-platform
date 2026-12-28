const LANDED = "landed";
// 系统里打开了「减少动态效果」
export const still = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// 点名要看的东西：滚到看得见，绿圈亮一下，说「就是它」
export function landOn(el) {
  if (!el) return;
  el.scrollIntoView({ block: "nearest" });
  if (still()) return;
  const ring = (alpha, offset) => ({ outline: `3px solid rgba(94, 139, 112, ${alpha})`, outlineOffset: `${offset}px` });
  el.animate([ring(0.9, 0), ring(0, 6)], { id: LANDED, duration: 1100, easing: "ease-out" });
}

// 每一页在「现在看着的那一块」上写 data-land；几块叠着时，后写的在上面。写了是哪一种引用的（data-land="inbox"），只有去看那一种才亮它。
// 已经亮过哪一处的不再亮。返回有没有可亮的
export function landHere(page, type) {
  if (!page) return false;
  if (page.getAnimations({ subtree: true }).some((a) => a.id === LANDED)) return true;
  const block = page.querySelector(`[data-land="${type}"]`) || [...page.querySelectorAll("[data-land='']")].at(-1);
  landOn(block);
  return !!block;
}
