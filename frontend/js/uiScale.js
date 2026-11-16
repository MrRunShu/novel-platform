// 以画布的 1600 宽为设计基准整体缩放：窗口宽 / 1600，夹在 [0.8, 1.5]。
// 小于 0.8 再缩字就看不清，宁可压缩内容区；大于 1.5 再放大会显得笨重，多出的宽度交给内容区。
const BASE_WIDTH = 1600;
const MIN_SCALE = 0.8;
const MAX_SCALE = 1.5;

export const clampScale = (width) => Math.min(MAX_SCALE, Math.max(MIN_SCALE, width / BASE_WIDTH));

export function uiScale() {
  return Number(document.documentElement.style.getPropertyValue("--ui-scale")) || 1;
}

// resize 连着触发，用 rAF 合并成每帧至多一次
export function installUiScale() {
  let pending = false;
  const apply = () => {
    pending = false;
    document.documentElement.style.setProperty("--ui-scale", String(clampScale(window.innerWidth)));
  };
  apply();
  window.addEventListener("resize", () => {
    if (!pending) {
      pending = true;
      requestAnimationFrame(apply);
    }
  });
}
