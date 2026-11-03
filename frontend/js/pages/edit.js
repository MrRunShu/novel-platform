// 可编辑页：左边改文字，右边实时预览。保存时带上本站的全部文档（包括没切到的）。
import { el, renderMarkdown, textarea } from "../dom.js";
import { btn, panel, note, docTabs } from "../ui.js";
import { worldSpec } from "./world_parts.js";

export function editSpec(p, send) {
  const drafts = { ...p.docs };
  const names = Object.keys(drafts);
  let cur = names[0];
  const area = el("div", { class: "stack" });

  function draw() {
    const preview = el("div", { class: "md" });
    const editor = textarea({
      class: "auto editor",
      value: drafts[cur],
      "aria-label": `编辑「${cur}」`,
      oninput: (ev) => {
        drafts[cur] = ev.target.value;
        renderMarkdown(preview, drafts[cur]);
      },
    });
    renderMarkdown(preview, drafts[cur]);
    area.replaceChildren(
      docTabs(names, cur, (n) => ((cur = n), draw())),
      el(
        "div",
        { class: "editgrid" },
        el("div", { class: "stack-sm" }, el("span", { class: "label" }, "编辑（Markdown 文字）"), editor),
        el("div", { class: "stack-sm" }, el("span", { class: "label" }, "预览（排好版的样子）"), el("div", { class: "preview" }, preview))
      )
    );
  }
  draw();

  // current 是跳走前的进度；current == total 说明是从通读页跳来的
  const from = p.current < p.total ? `第 ${p.current + 1} 站 · ${p.steps[p.current].title}` : "通读确认页";
  return worldSpec(p, "可编辑页", `直接修改「${p.title}」这一站的设定文字，保存或取消`, {
    main: [area],
    side: [
      panel(
        { title: "改好了？" },
        btn("保存并继续", { kind: "primary", onclick: () => send({ action: "save", docs: { ...drafts } }) }),
        btn("取消，不保存", { onclick: () => send({ action: "cancel" }) }),
        note("取消后回到你跳走前的那一页，什么都不会改。")
      ),
      panel(
        { title: "保存之后会发生什么", cls: "warn" },
        el("ul", { class: "small" }, el("li", {}, "你改的文字会直接存盘。"), el("li", {}, "后面已经定稿的站，默认只给你审阅现有稿子，不会重写，也不会白花模型调用。"),
          p.current < p.total && el("li", {}, `你从「${p.steps[p.current].title}」跳过来的那一站，保存后会从头重新问，没提交的草稿和已答内容会丢。`))
      ),
      panel({}, note("你是从这里跳过来的"), el("strong", {}, from)),
    ],
  });
}
