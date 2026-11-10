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

// 删除类确认框：挂到 parent 上并返回遮罩节点（调用方想强制关掉就 node.remove()）。
// Esc / 点遮罩 / 取消 关闭并把焦点还给打开它的元素；初始焦点在「取消」；Tab 只在两个按钮间转。
export function confirmDialog(parent, { title, text, confirmLabel = "确认删除", onConfirm }) {
  const opener = document.activeElement;
  const close = () => {
    mask.remove();
    if (opener?.isConnected) opener.focus();
  };
  const cancel = btn("取消", { onclick: close });
  const confirm = btn(confirmLabel, {
    kind: "danger",
    cls: "plan-confirm",
    onclick: () => {
      close();
      onConfirm();
    },
  });
  const box = el(
    "div",
    { class: "plan-dialog", role: "dialog", "aria-modal": "true", "aria-labelledby": "plan-dlg-title" },
    el("strong", { id: "plan-dlg-title", class: "plan-dlg-title" }, title),
    el("span", { class: "small" }, text),
    el("div", { class: "actions plan-dlg-actions" }, cancel, confirm)
  );
  const mask = el("div", { class: "plan-mask", onclick: (ev) => ev.target === mask && close() }, box);
  box.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") return close();
    if (ev.key !== "Tab") return;
    if (ev.shiftKey && document.activeElement === cancel) (ev.preventDefault(), confirm.focus());
    else if (!ev.shiftKey && document.activeElement === confirm) (ev.preventDefault(), cancel.focus());
  });
  parent.append(mask);
  cancel.focus();
  return mask;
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
