import { scaleOf } from "./zoom.js";

const GAP = 12; // 离裁切边至少这么远

// 弹层贴着 el 开，上面、下面各还有多高（排版像素）。边界是窗口，或者外层会裁切的容器
export function roomAround(el) {
  let top = 0;
  let bottom = window.innerHeight;
  for (let box = el.parentElement; box && box !== document.body; box = box.parentElement) {
    if (!/(auto|scroll|hidden|clip)/.test(getComputedStyle(box).overflowY)) continue;
    const at = box.getBoundingClientRect();
    top = Math.max(top, at.top);
    bottom = Math.min(bottom, at.bottom);
  }
  const at = el.getBoundingClientRect();
  const k = scaleOf(el);
  return { above: (at.top - top) / k - GAP, below: (bottom - at.bottom) / k - GAP };
}
