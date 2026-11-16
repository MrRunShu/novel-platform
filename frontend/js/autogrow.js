// 文本框随内容增高，高度上限由 CSS 的 max-height 管（超出后框内滚动）。
// 不用 CSS 的 field-sizing:content：老浏览器不认。
function fit(el) {
  el.style.height = "auto";
  el.style.height = `${el.scrollHeight + el.offsetHeight - el.clientHeight}px`; // 补上边框
}

export const autoGrow = {
  mounted(el) {
    el.addEventListener("input", () => fit(el));
    fit(el);
  },
  updated: fit,
};
