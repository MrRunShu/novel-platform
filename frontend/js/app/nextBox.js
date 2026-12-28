// 聊天栏最上面那个框（ui/NextBox.js）写什么。纯函数。
import { jobText } from "../labels/base.js";
import { NEXT } from "./labels.js";

const idle = (text, tip = text) => ({ state: "idle", small: NEXT.small, text, tip });
const here = (text, tip = text) => ({ state: "here", small: NEXT.yours, text, tip, button: NEXT.here });

// 后端给的按钮上的字太短，看不出是第几张、是不是接着写：知道这张卡写到哪了就说清
function labelOf({ kind, label }, route) {
  if (NEXT.cards[kind]) return NEXT.cards[kind];
  if (kind === "stage" && route) return route.stages.length ? NEXT.nextStage : NEXT.firstStage;
  const half = kind === "write" && route?.chapters.find((c) => c.status === "partial");
  return half ? NEXT.resume(half.no) : label;
}

// 写章时另有进度那一行说到了哪一步，这里只说是哪件事
function runText(run) {
  const what = { write: NEXT.write, rewrite: NEXT.rewrite }[run.kind];
  return what ? what(run.n) : jobText(run).replace(NEXT.now, "");
}

const titleOf = ({ draft, title, body, things, edits }) => (things && NEXT.things(things.length)) || (edits && NEXT.edits(edits.length)) || (draft && !(draft.kind === "stage" && draft.stage) ? NEXT.draft[draft.kind](draft.no) : title || body);

/**
 * run 是占着这一页的、AI 正在干的活（cardShapes.js 的 toRun，没有是 null）；card 是右边摆在最前的、等他动手的那张卡；
 * next 是后端说的下一步 { kind, label, text }，error 是没读出来的原因；route 是他正开着的那张故事卡的路线图，不在故事卡页是空的。
 * 别的页上 AI 正干着（next 是 busy）：state 是 see，点了过去看。在别的页，写后端那句完整的话：光说「定第 3 章」不知道是哪张卡。
 */
export function nextBox({ run, card, next, error, route }) {
  if (run) return { state: "running", small: NEXT.now, text: runText(run), tip: jobText(run), button: NEXT.stop };
  if (card?.type === "story") return here(NEXT.story);
  // 有一件等他定的（采纳、采用、选一个）：先定它。出错的那种，下一步本来就是接着做
  if (card && !card.canWait && card.type !== "error") return here(titleOf(card), next?.text);
  if (!next) return idle(error ? NEXT.failed : NEXT.loading, error);
  if (next.kind === "answer") return card ? here(titleOf(card), next.text) : { state: "todo", small: NEXT.yours, text: next.text, tip: next.text, button: NEXT.go };
  if (next.kind === "busy" && next.target) return { state: "see", small: NEXT.now, text: next.text.replace(NEXT.now, ""), tip: next.text, button: NEXT.see };
  if (!next.label) return idle(next.text);
  return { state: "todo", small: NEXT.small, text: route || NEXT.cards[next.kind] ? labelOf(next, route) : next.text, tip: next.text, button: NEXT.go };
}
