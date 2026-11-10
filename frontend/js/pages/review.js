// 稿子审阅页：看这一站写出的文档，同意或写意见重写。
import { el, mdBox } from "../dom.js";
import { btn, panel, note, docTabs, feedbackInput } from "../ui.js";
import { worldSpec, backPanel, abandonPanel } from "./world_parts.js";

export function reviewSpec(p, send) {
  const names = Object.keys(p.docs);
  let cur = names[0];
  const body = el("div", { class: "docbox" });
  const draw = () => body.replaceChildren(docTabs(names, cur, (n) => ((cur = n), draw())), mdBox(p.docs[cur] ?? ""));
  draw();

  const feedback = feedbackInput("比如：反派不要太脸谱化，加一点他自己的苦衷");
  const object = () => {
    const text = feedback.take();
    if (text) send({ action: "object", feedback: text });
  };

  return worldSpec(p, "稿子审阅页", `看「${p.title}」这一站写出的设定，决定同意还是重写`, {
    main: [
      body,
      p.suggestions?.length > 0 &&
        el("details", { class: "panel fold" }, el("summary", {}, `模型的建议（${p.suggestions.length} 条，点开看）`), el("ul", { class: "muted" }, p.suggestions.map((s) => el("li", {}, s)))),
    ],
    side: [
      panel(
        { title: "满意吗？" },
        btn(p.away ? "同意，存盘并回到刚才的页面" : "同意，进入下一站", { kind: "primary", onclick: () => send({ action: "approve" }) }),
        note("同意后这一站的设定才会存盘。")
      ),
      panel({ title: "不满意？写下修改意见" }, ...feedback.nodes, btn("按意见修改", { kind: "outline", onclick: object }), note("模型会先判断要不要问你几个问题，再改写。")),
      !p.away && backPanel(p, send, true),
      p.away && abandonPanel(send),
    ],
  });
}
