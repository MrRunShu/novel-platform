// 通读确认页：问题只是提醒，不自动改；由作者决定去改、整站重做还是直接结束。
import { el } from "../dom.js";
import { btn, panel, note, rowBtn } from "../ui.js";
import { worldSpec, stationLabel } from "./world_parts.js";

export function finalSpec(p, send) {
  const issueCard = (it, n) => {
    const i = p.steps.findIndex((s) => s.id === it.step); // step 缺失或不在清单里就不给入口
    return el(
      "article",
      { class: "panel issue" },
      el("div", { class: "issue-head" }, el("span", { class: "tag warn" }, it.doc), el("strong", {}, `⚠ ${it.problem}`)),
      it.quote && el("blockquote", {}, `原文：${it.quote}`),
      i >= 0 && btn(`去改：${stationLabel(p, i)} →`, { kind: "outline", onclick: () => send({ action: "goto", step: it.step, issue: n }) })
    );
  };
  const n = p.issues.length;
  return worldSpec(p, "通读确认页", "模型通读完所有设定，看看它找出的问题，决定去改还是确定结束", {
    main: [
      el(
        "div",
        { class: "stack-sm" },
        el("h1", {}, n ? `通读发现 ${n} 处可能的问题` : "没有发现明显问题"),
        n > 0 && el("p", { class: "muted" }, "这些只是提醒，不会自动修改。你可以点「去改」回到对应那一站，也可以无视直接确定。")
      ),
      p.issues.map(issueCard),
    ],
    side: [
      panel({ title: "不用改了？" }, btn("确定，补完结束", { kind: "primary", onclick: () => send({ action: "confirm" }) }), note("结束后去「设定库」随时查看和修改。")),
      panel(
        { title: "想某一站整个重来？" },
        note("从那一站的问题开始重新问，其他站的设定原样保留。"),
        el("div", { class: "stack-sm" }, p.steps.map((s, i) => rowBtn(`重做 ${stationLabel(p, i)}`, () => send({ action: "redo", step: s.id }))))
      ),
    ],
  });
}
