// 世界观各页共用的零件：阶段条规格、「想回头改」面板。
import { stepsBar } from "../layout.js";
import { btn, panel, note, rowBtn } from "../ui.js";
import { el } from "../dom.js";

export const stationLabel = (p, i) => `${i + 1} · ${p.steps[i].title}`;

// 已定稿的站才能回去改：下标 < current
const finishedSteps = (p) => p.steps.map((s, i) => ({ ...s, i })).slice(0, p.current);

export function worldSpec(p, phase, doing, { metaExtra = "", tone, ...rest } = {}) {
  // 五站都写完（通读，或通读时出错）时没有「当前站」；跳回改某一站期间 index 是正在改的那一站，不算
  const finished = p.current >= p.total && !p.away;
  return {
    phase,
    doing,
    tone,
    meta: (finished ? "最后一步" : `第 ${p.index + 1} 站 / 共 ${p.total} 站`) + metaExtra,
    progress: stepsBar(p.steps, { current: p.current, active: finished ? -1 : p.index, err: tone === "err" }),
    ...rest,
  };
}

// 问题卡和稿子审阅页的「想回头改」：本站上一轮（hasRound 由调用方按各页规则给）+ 已定稿的站
export function backPanel(p, send, hasRound, canBack = false) {
  const done = finishedSteps(p);
  if (!hasRound && !canBack && !done.length) return null;
  return panel(
    { title: "想回头改？" },
    hasRound && rowBtn("回到本站上一轮问询（答案会填好）", () => send({ action: "back_round" })),
    canBack && el(
      "div",
      { class: "stack-sm" },
      rowBtn("回到上一站的审阅（稿子和答案都保留）", () => send({ action: "back" })),
      note("到了上一站的审阅页，再点「回到本站上一轮问询」，就能重新答那一站的问题（答案会填好）。")
    ),
    done.length > 0 &&
      el(
        "div",
        { class: "stack-sm" },
        note("回到已经定稿的站，直接改文字"),
        done.map((s) => rowBtn(`${stationLabel(p, s.i)}  →`, () => send({ action: "goto", step: s.id })))
      )
  );
}

// 跳回改某一站期间的出口：丢掉这次修改（稿子、意见、意见轮的问答），不写盘，回到跳走前的页面
export function abandonPanel(send) {
  return panel(
    { title: "不想改了？" },
    btn("放弃修改，回到刚才的页面", { kind: "ghost", onclick: () => send({ action: "cancel" }) }),
    note("这一站的设定保持原文，不会存盘。")
  );
}
