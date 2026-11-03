// 各页共用的小部件：按钮、面板、说明文字、文档标签。
import { el, textarea } from "./dom.js";

// kind：primary 主操作 / secondary / outline 次要主操作 / ghost 文字按钮 / danger / warn
export const btn = (label, { kind = "secondary", cls = "", ...rest } = {}) =>
  el("button", { type: "button", class: `btn ${kind} ${cls}`, ...rest }, label);

// 侧栏里整行宽的按钮
export const rowBtn = (label, onclick) => btn(label, { cls: "block", onclick });

export const panel = ({ title, cls = "" } = {}, ...kids) =>
  el("section", { class: `panel ${cls}` }, title && el("h2", { class: "panel-title" }, title), ...kids);

export const note = (text) => el("span", { class: "note" }, text);

// 行内的输入提示（不发请求时用）；带符号，不只靠颜色
export const inlineError = () => el("p", { class: "inline-error", role: "alert", hidden: true });
export function showInline(node, text) {
  node.textContent = text ? `⚠ ${text}` : "";
  node.hidden = !text;
}

// 按文档名动态生成的标签；多了自动换行
export const docTabs = (names, current, onPick) =>
  el(
    "div",
    { class: "tabs", role: "group", "aria-label": "文档" },
    names.map((n) => el("button", { type: "button", class: "tab", "aria-pressed": String(n === current), onclick: () => onPick(n) }, n))
  );

// 「写下修改意见」：多行输入 + 行内提示。take() 返回去掉首尾空白的意见；为空时提示、聚焦并返回 null，调用方就不发请求。
export function feedbackInput(placeholder) {
  const area = textarea({ rows: 6, placeholder });
  const hint = inlineError();
  return {
    nodes: [area, hint],
    take() {
      const text = area.value.trim();
      showInline(hint, text ? "" : "请先写下修改意见。");
      if (!text) area.focus();
      return text || null;
    },
  };
}
