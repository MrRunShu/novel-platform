// 开始页：选模式、写一句话想法。开始前拿不到站清单，所以不做「从哪一站开始」。
import { el, textarea } from "../dom.js";
import { btn, panel, note } from "../ui.js";

const MODES = [
  { id: "detailed", name: "详细问询", text: "一站一站问你问题，你回答，模型再写出这一站的设定，你审阅后进入下一站。想要掌控每一处，选这个。", route: "每站会有：问题卡 → 稿子审阅页" },
  { id: "quick", name: "快速生成", text: "你只写一句想法（可以不写），模型一路把所有站的设定写完，最后给你通读一遍。图省事选这个。", route: "只会看到：通读确认页" },
];

export function startSpec(start) {
  let mode = "detailed";
  const cards = MODES.map((m) => {
    const radio = el("input", { type: "radio", name: "mode", value: m.id, checked: m.id === mode });
    const card = el("label", { class: "mode" }, el("span", { class: "mode-head" }, radio, el("strong", {}, m.name)), el("span", {}, m.text), note(m.route));
    radio.addEventListener("change", () => {
      mode = m.id;
      cards.forEach((c) => c.classList.toggle("on", c === card));
    });
    return card;
  });
  cards[0].classList.add("on");
  const idea = textarea({ rows: 4, placeholder: "比如：穿越到东晋，主角是个现代废物，却获得了超强的金手指" });

  return {
    phase: "开始页",
    doing: "选一种方式，开始补完这本书的世界观",
    main: [
      el("h1", {}, "你想怎么补完？"),
      el("div", { class: "modes" }, cards),
      panel(
        {},
        el("label", { class: "stack-sm" }, el("span", { class: "label" }, "一句话想法 ", el("span", { class: "muted normal" }, "（快速生成时用，详细问询可以不填）")), idea),
        el("div", { class: "actions top-line" }, btn("开始补完", { kind: "primary", onclick: () => start({ mode, idea: idea.value }) }), note("模型需要一点时间，请耐心等。"))
      ),
    ],
    side: [panel({ title: "已经开始过了？", cls: "warn" }, note("如果这本书有进行中的补完，不会显示这一页，会直接回到你上次停下的那一页。"))],
  };
}

export function doneSpec(novelId) {
  return {
    phase: "补完完成",
    doing: "世界观补完已经结束，去设定库看看，或者开始写章节",
    cls: "solo",
    main: [
      panel(
        { title: "✓ 世界观补完已完成" },
        note("设定文档已经存好，随时可以在设定库里查看和修改。"),
        el("div", { class: "actions" }, el("a", { class: "btn primary", href: `#/n/${novelId}/library` }, "去设定库"), el("a", { class: "btn secondary", href: `#/n/${novelId}/chapters` }, "去写章节"))
      ),
    ],
  };
}
