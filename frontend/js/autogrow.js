// 文本框随内容增高，高度上限由 CSS 的 max-height 管（超出后框内滚动）。
// 不用 CSS 的 field-sizing:content：老浏览器不认。
function fit(el) {
  el.style.height = "auto";
  el.style.height = `${el.scrollHeight + el.offsetHeight - el.clientHeight}px`; // 补上边框
}

// 框变宽变窄时折行也变了，要重新量；只看宽，不然自己改高度又把自己叫起来
const widths = new WeakMap();
const sizes = new ResizeObserver((seen) => {
  for (const { target, contentRect } of seen) {
    if (widths.get(target) === contentRect.width) continue;
    widths.set(target, contentRect.width);
    fit(target);
  }
});

export const autoGrow = {
  mounted(el) {
    el.addEventListener("input", () => fit(el));
    fit(el);
    sizes.observe(el);
  },
  beforeUnmount: (el) => sizes.unobserve(el),
  updated: fit,
};
