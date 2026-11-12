// DOM 小工具：建元素、textarea 自动增高、Markdown 渲染。除 Markdown 外一律 textContent，避免注入。

export function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e) e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...kids.flat(Infinity).filter((k) => k != null && k !== false));
  return e;
}

// replaceChildren 会把 false/undefined/嵌套数组变成文字，所以替换子节点统一走这里
export function fill(box, kids) {
  box.replaceChildren(...[kids].flat(Infinity).filter((k) => k != null && k !== false));
}

// 高度跟内容走：输入时重算；宽度变化（换行变了）时也重算。
function autosize(ta) {
  const fit = () => {
    ta.style.height = "auto";
    ta.style.height = `${ta.scrollHeight + ta.offsetHeight - ta.clientHeight}px`;
  };
  let width = 0;
  new ResizeObserver(() => {
    if (ta.offsetWidth !== width) {
      width = ta.offsetWidth;
      fit();
    }
  }).observe(ta);
  ta.addEventListener("input", fit);
}

// 页面里所有多行输入都从这里建
export function textarea(props = {}) {
  const t = el("textarea", { rows: 3, class: "auto", ...props });
  autosize(t);
  return t;
}

// ---- Markdown：库从 CDN 动态加载，失败就降级成纯文本，页面不能白屏 ----
const MARKED = "https://cdn.jsdelivr.net/npm/marked@12.0.2/lib/marked.esm.js";
const PURIFY = "https://cdn.jsdelivr.net/npm/dompurify@3.1.6/dist/purify.es.mjs";

let loader = null;
function loadMarkdown() {
  loader ??= Promise.all([import(MARKED), import(PURIFY)])
    .then(([m, p]) => (text) => p.default.sanitize(m.marked.parse(text, { async: false })))
    .catch(() => {
      loader = null; // 网络恢复后下次还能再试
      return null;
    });
  return loader;
}

export async function renderMarkdown(target, text) {
  const seq = (target._mdSeq = (target._mdSeq ?? 0) + 1); // 库首次加载时，丢掉已过期的渲染请求
  target.textContent = text; // 库还没到时先显示原文，不留空白
  const render = await loadMarkdown();
  if (target._mdSeq !== seq) return;
  target.classList.toggle("plain", !render);
  if (render) target.innerHTML = render(text); // 经 DOMPurify 清洗；另一处 innerHTML 是 layout.js 里的静态 SVG
}

export function mdBox(text, cls = "") {
  const box = el("div", { class: `md ${cls}` });
  renderMarkdown(box, text);
  return box;
}

// 段落分行显示：模型的正文用换行分段
export const prose = (body) => el("div", { class: "prose" }, body.split(/\n+/).filter((l) => l.trim()).map((l) => el("p", {}, l.trim())));
