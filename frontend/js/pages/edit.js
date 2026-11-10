// 可编辑页：左边改文字，右边实时预览。保存时带上本站的全部文档（包括没切到的）。
import { el, renderMarkdown, textarea } from "../dom.js";
import { btn, panel, note, docTabs, feedbackInput } from "../ui.js";
import { worldSpec } from "./world_parts.js";

export function editSpec(p, send) {
  const drafts = { ...p.docs };
  const names = Object.keys(drafts);
  let cur = names.includes(p.issue?.doc) ? p.issue.doc : names[0];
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
      ...[issueBox(editor)].filter(Boolean), // replaceChildren(null) 会把字符串 "null" 画出来
      docTabs(names, cur, (n) => ((cur = n), draw())),
      el(
        "div",
        { class: "editgrid" },
        el("div", { class: "stack-sm" }, el("span", { class: "label" }, "编辑（Markdown 文字）"), editor),
        el("div", { class: "stack-sm" }, el("span", { class: "label" }, "预览（排好版的样子）"), el("div", { class: "preview" }, preview))
      )
    );
  }
  // 从通读页某条问题跳来时，把问题和原文引文放在编辑框上方；引文在当前文件里就能一键定位
  function issueBox(editor) {
    const it = p.issue;
    if (!it) return null;
    const miss = note("原文已被改过或不在这个文件里");
    miss.hidden = true;
    // 用户可能已在编辑框里打过字，所以点击时才按编辑框当前内容找位置
    const locate = () => {
      const at = editor.value.indexOf(it.quote);
      miss.hidden = at >= 0;
      if (at < 0) return;
      editor.focus();
      editor.setSelectionRange(at, at + it.quote.length);
    };
    return el(
      "article",
      { class: "panel issue" },
      el("div", { class: "issue-head" }, el("span", { class: "tag warn" }, it.doc), el("strong", {}, `⚠ ${it.problem}`)),
      it.quote && el("blockquote", {}, `原文：${it.quote}`),
      it.quote && btn("在编辑框里选中这段原文", { kind: "outline", onclick: locate }),
      it.quote && miss
    );
  }
  draw();

  const feedback = feedbackInput("写下你想怎么改，比如：把主角的动机写得更具体，别太笼统");
  const object = () => {
    const text = feedback.take();
    if (text) send({ action: "object", feedback: text, docs: { ...drafts } });
  };

  // current 是跳走前的那一站；current == total 说明是从通读页跳来的。下一站就是跳走前那一站时没有「看下一站」，只能回去
  const origin = p.current < p.total ? `第 ${p.current + 1} 站 · ${p.steps[p.current].title}` : "通读确认页";
  const hasNext = p.index + 1 < p.current;
  return worldSpec(p, "可编辑页", `看看「${p.title}」这一站的设定，要改就改，没什么要改就往下`, {
    main: [area],
    side: [
      panel(
        { title: "有意见？写下来" },
        ...feedback.nodes,
        btn("按意见让模型处理", { kind: "primary", onclick: object }),
        note("模型会直接改，或先问你几个问题；同意之前不存盘。")
      ),
      panel({ title: "自己改好了" }, btn("保存修改", { onclick: () => send({ action: "save", docs: { ...drafts } }) })),
      panel(
        { title: "没什么要改" },
        hasNext && btn(`看下一站：${p.steps[p.index + 1].title}`, { onclick: () => send({ action: "next" }) }),
        btn(`回到「${origin}」`, { onclick: () => send({ action: "cancel" }) })
      ),
    ],
  });
}
