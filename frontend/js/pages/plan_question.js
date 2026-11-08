// 规划的问题卡：卡本身和世界观共用（questionBody），侧栏按卷纲 / 故事卡各自配。
import { el } from "../dom.js";
import { btn, panel, note, rowBtn } from "../ui.js";
import { planSpec } from "./plan_parts.js";

const SUMMARY_LEN = 80;
const brief = (s) => (s.length > SUMMARY_LEN ? `${s.slice(0, SUMMARY_LEN)}…` : s);

export function planQuestionSpec(p, send, extra) {
  // 动态 import 会让这里变 async；questionBody 在 question.js 里，直接静态引入
  return build(p, send, extra);
}

import { questionBody } from "./question.js";

function build(p, send, extra) {
  const { card } = questionBody(p, send);
  const back = (label) => rowBtn(label, () => send({ action: "back_round" }));
  const discard = () => btn("放弃本次", { kind: "danger", cls: "block", onclick: () => send({ action: "discard" }) });
  const giveUp = note("结束这次流程，已经保存的内容不受影响。");

  if (p.target === "outline") {
    return planSpec(p, "卷纲讨论", "和你商量这一卷想讲什么故事", {
      now: 0,
      meta: `本次第 ${p.round + 1} 轮`,
      main: [card],
      side: [panel({ title: "想回头改？" }, p.can_back && back("回到上一轮（答案会填好）"), discard(), giveUp)],
    });
  }

  const boardHref = `#/n/${extra.id}/plan/board`;
  const outline = (extra.outline ?? "").trim();
  return planSpec(p, "故事卡讨论", "和你商量新的一张故事卡这一轮想达成什么", {
    now: 1,
    meta: `第一卷 · 本次第 ${p.round + 1} 轮`,
    main: [card],
    side: [
      panel(
        { title: "这一卷的卷纲" },
        el("span", { class: outline ? "small" : "small muted" }, outline ? brief(outline) : "还没有卷纲"),
        el("a", { href: boardHref }, "看整卷一览 →")
      ),
      panel(
        { title: `已有的故事卡（${extra.cards.length} 张）` },
        extra.cards.length === 0 && el("span", { class: "small muted" }, "还没有故事卡"),
        extra.cards.map((c) =>
          el("div", { class: "actions" }, el("span", { class: "tag" }, `#${c.id}`), el("span", { class: "small" }, c.title), c.position && note(c.position))
        ),
        el("a", { href: boardHref }, "看整卷一览 →")
      ),
      panel({ title: "想回头改？" }, p.can_back && back("回到上一轮（答案会填好）"), discard(), giveUp),
      panel(
        { title: "不想被问？", cls: "warn" },
        note("故事卡可以随便写，甚至直接写中间。点下面，自己写一张。"),
        btn("我自己写这张卡", { kind: "warn", onclick: extra.writeInstead })
      ),
    ],
  });
}
