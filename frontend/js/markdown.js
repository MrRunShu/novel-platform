// 库从 CDN 加载，失败就降级成纯文本，页面不能白屏。
let loader = null;
function load() {
  loader ??= Promise.all([import("marked"), import("dompurify")])
    .then(([m, p]) => {
      const purify = p.default;
      // 正文是模型写的，当作不可信：链接一律不带来源、不给新页面控制权
      purify.addHook("afterSanitizeAttributes", (node) => {
        if (node.tagName === "A") node.setAttribute("rel", "noopener noreferrer");
      });
      // style 能把内容铺满整页盖住界面；img 会向外部地址发请求（泄露阅读行为），设定和章节里用不到图
      const options = { FORBID_ATTR: ["style"], FORBID_TAGS: ["img"] };
      // 卷纲里 AI 补写的节，标题后面带“（✦ AI 建议）”：渲染成小标（画布上的“✦ AI 建议”，淡桂花色）
      const aiMark = (html) => html.replaceAll("（✦ AI 建议）", ' <span class="md-ai">✦ AI 建议</span>');
      return (text) => aiMark(purify.sanitize(m.marked.parse(text, { async: false }), options));
    })
    .catch(() => {
      loader = null; // 网络恢复后下次还能再试
      return null;
    });
  return loader;
}

const escapeHtml = (s) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

export async function renderMarkdown(text) {
  const render = await load();
  return render ? render(text) : `<div class="md-plain" style="white-space:pre-wrap">${escapeHtml(text)}</div>`;
}
