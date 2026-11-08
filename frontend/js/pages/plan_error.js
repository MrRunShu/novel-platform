// 规划的出错页：文案同世界观，另外给「回到上一轮」和「放弃本次」。
import { errorCard } from "../layout.js";
import { el } from "../dom.js";
import { btn } from "../ui.js";
import { planSpec } from "./plan_parts.js";

export function planErrorSpec(p, send) {
  const outline = p.target === "outline";
  // 三个按钮放一排（重试主按钮在前），所以不用 errorCard 自带的 retry
  const actions = el(
    "div",
    { class: "row" },
    btn("重试", { kind: "primary", onclick: () => send({ action: "retry" }) }),
    p.can_back && btn("回到上一轮问询", { onclick: () => send({ action: "back_round" }) }),
    btn("放弃本次", { kind: "danger", onclick: () => send({ action: "discard" }) })
  );
  return planSpec(p, "出错页", `${outline ? "卷纲" : "故事卡"}这一步，模型出错了，等你点重试`, {
    now: outline ? 0 : 1,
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
