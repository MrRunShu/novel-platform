// 库从 CDN 加载，失败就降级成纯文本，页面不能白屏。
let loader = null;
function load() {
  loader ??= Promise.all([import("marked"), import("dompurify")])
    .then(([m, p]) => {
      const purify = p.default;
      // 正文是模型写的，当作不可信：链接一律不带来源、不给新页面控制权。
      // 外面的链接开新标签页（在本页打开会丢掉正在进行的对话和问题卡）；"#/…"是站内页面，照常在本页走
      purify.addHook("afterSanitizeAttributes", (node) => {
        if (node.tagName !== "A") return;
        node.setAttribute("rel", "noopener noreferrer");
        const href = node.getAttribute("href");
        if (href && !href.startsWith("#")) node.setAttribute("target", "_blank");
      });
      // style 能把内容铺满整页盖住界面；img 会向外部地址发请求（泄露阅读行为），设定和章节里用不到图
      const options = { FORBID_ATTR: ["style"], FORBID_TAGS: ["img"] };
      // 卷纲里 AI 补写的节，标题后面带“（✦ AI 建议）”：渲染成小标（画布上的“✦ AI 建议”，淡桂花色）
      const aiMark = (html) => html.replaceAll("（✦ AI 建议）", ' <span class="md-ai">✦ AI 建议</span>');
      return (text) => aiMark(purify.sanitize(m.marked.parse(fixCjkEmphasis(text), { async: false }), options));
    })
    .catch(() => {
      loader = null; // 网络恢复后下次还能再试
      return null;
    });
  return loader;
}

// CommonMark 的 flanking 规则：闭合的 ** 前面是标点、后面紧跟文字时不认（**“幸运天平的去向”**接着正文），星号会原样显示；
// 开头的 ** 后面是标点、前面紧跟文字时同理。只在这两种情形把不跨行的 **…**、*…* 改写成 <strong>、<em>，
// 其余仍交给 marked；围栏代码和行内代码里的内容原样不动。无依赖的纯函数，可单独验证。
const CODE = /^[ \t]*(```|~~~)[^\n]*\n[\s\S]*?(?:^[ \t]*\1[^\n]*$|(?![\s\S]))|(`+)[^`\n](?:[^\n]*?[^`\n])??\2(?!`)/gm;
const EMPHASIS = [
  [/(?<![*\\])\*\*(?!\*)(?=\S)([^*\n]+?)(?<=\S)\*\*(?!\*)/gu, "strong"],
  [/(?<![*\\\w])\*(?!\*)(?=\S)([^*\n]+?)(?<=\S)\*(?!\*)/gu, "em"],
];
const isPunct = (ch) => /[\p{P}\p{S}]/u.test(ch);
const isWord = (ch) => /[^\s\p{P}\p{S}]/u.test(ch);

export function fixCjkEmphasis(text) {
  const fix = (part) =>
    EMPHASIS.reduce(
      (out, [re, tag]) =>
        out.replace(re, (all, inner, at, whole) => {
          const before = whole[at - 1] ?? "";
          const after = whole[at + all.length] ?? "";
          const stuckAfter = isPunct(inner.at(-1)) && isWord(after);
          const stuckBefore = isPunct(inner[0]) && isWord(before);
          return stuckAfter || stuckBefore ? `<${tag}>${inner}</${tag}>` : all;
        }),
      part,
    );
  let out = "";
  let last = 0;
  for (const m of text.matchAll(CODE)) {
    out += fix(text.slice(last, m.index)) + m[0];
    last = m.index + m[0].length;
  }
  return out + fix(text.slice(last));
}

const escapeHtml = (s) => s.replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

export async function renderMarkdown(text) {
  const render = await load();
  return render ? render(text) : `<div class="md-plain" style="white-space:pre-wrap">${escapeHtml(text)}</div>`;
}
