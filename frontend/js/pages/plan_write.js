// 「我自己写这张卡」：不经过模型，直接写一张故事卡存盘。
import { api, novelPath } from "../api.js";
import { el, textarea } from "../dom.js";
import { btn, panel, note, inlineError, showInline } from "../ui.js";
import { POSITIONS } from "./plan_parts.js";

export async function planWritePage({ id, view, go }) {
  const board = `#/n/${id}/plan/board`;
  const area = textarea({
    rows: 16,
    class: "auto editor",
    "aria-label": "故事卡正文",
    placeholder: "第一行写标题（前面加 # 也行），下面想写什么都可以：这几章想达成什么、推动主线还是支线、大概怎么走……",
  });
  const hint = inlineError();
  const select = el(
    "select",
    { "aria-label": "建议位置" },
    POSITIONS.map((o) => el("option", { value: o.value }, o.label))
  );

  // 正文为空在这里拦住，不发请求
  function save() {
    const body = area.value.trim();
    showInline(hint, body ? "" : "正文不能为空。");
    if (!body) return area.focus();
    // POST 不幂等：网络错误时可能已经建好，重试会重复建卡，所以不给重试
    view.run(() => api("POST", novelPath(id, "/plan/cards"), { position: select.value, body }), () => go(board), {
      canRetry: () => false,
    });
  }

  view.set({
    phase: "我自己写这张卡",
    doing: "自己写一张故事卡，写完保存",
    main: [
      panel(
        {},
        el("div", { class: "actions" }, el("strong", {}, "故事卡正文"), note("编号保存时自动生成")),
        area,
        hint,
        note("不用分字段，写成一段自由文本就行。第一行会当作这张卡的标题显示在整卷一览里。")
      ),
    ],
    side: [
      panel(
        {},
        el("label", { class: "stack-sm" }, el("span", { class: "label" }, "建议位置（可不填）"), select),
        btn("保存这张卡", { kind: "primary", onclick: save }),
        note("如果不确定是否已经保存，请先回整卷一览看看，再决定要不要重新保存"),
        btn("取消，回整卷一览", { onclick: () => go(board) })
      ),
    ],
  });
  area.focus();
}
