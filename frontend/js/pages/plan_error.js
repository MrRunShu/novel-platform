// 规划的出错页：文案同世界观，另外给「回到上一轮」和「放弃本次」。
import { errorCard } from "../layout.js";
import { el } from "../dom.js";
import { btn } from "../ui.js";
import { planSpec, CHAPTER_FLOW, CARD_EDIT_FLOW } from "./plan_parts.js";

export function planErrorSpec(p, send) {
  // 按目标选文案和流程条：卷纲、故事卡、章、改卡各一套
  const what = { outline: { name: "卷纲", now: 0 }, card: { name: "故事卡", now: 1 }, chapter: { name: "写章", now: 0, flow: CHAPTER_FLOW }, card_edit: { name: "改卡", now: 0, flow: CARD_EDIT_FLOW } }[p.target];
  // 三个按钮放一排（重试主按钮在前），所以不用 errorCard 自带的 retry
  const actions = el(
    "div",
    { class: "row" },
    btn("重试", { kind: "primary", onclick: () => send({ action: "retry" }) }),
    p.can_back && btn("回到上一轮问询", { onclick: () => send({ action: "back_round" }) }),
    btn("放弃本次", { kind: "danger", onclick: () => send({ action: "discard" }) })
  );
  return planSpec(p, "出错页", `${what.name}这一步，模型出错了，等你点重试`, {
    now: what.now,
    flow: what.flow,
    tone: "err",
    cls: "solo",
    main: [
      errorCard({
        title: "这一步出错了",
        lead: "模型这次没有按要求回复，所以没能继续。你已经答过的内容都还在，没有丢。",
        detail: p.message,
        extra: actions,
        large: true,
      }),
    ],
  });
}
