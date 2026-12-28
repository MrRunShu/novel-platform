// 审核里页面和聊天栏都要算的：在哪个位上跑、第几轮、正在干什么。全是纯函数，除了 roundOf 记着数到过第几轮。
import { REVIEW } from "./labels.js";

export const MOST_ROUNDS = 3; // 和后端一样
const BROKE = ["failed", "interrupted"];

// 审核占的位：和写章不是同一个，所以一张卡上能一边审一边写
export const reviewOwner = (cardId) => `review:${cardId}`;

// 后端只说「已经改过几轮」，而且改完一章就加一：改到一半时分不清是这一轮还是上一轮。数到过的不往回退
const reached = new Map();
export function roundOf(id, { step, round }) {
  const now = step === "checking" ? Math.min(round + 1, MOST_ROUNDS) : Math.max(round, 1);
  const most = Math.max(now, reached.get(id) || 0);
  reached.set(id, most);
  return most;
}

// 几章的号写成一句：连着的写头尾，不连着的照实分开，「17、19～21」
export function told(chapters) {
  const runs = [];
  for (const no of chapters.map((c) => c.no).sort((a, b) => a - b)) {
    if (runs.at(-1)?.[1] === no - 1) runs.at(-1)[1] = no;
    else runs.push([no, no]);
  }
  return runs.map(([from, to]) => (from === to ? `${from}` : `${from}～${to}`)).join("、");
}
export const titleOf = ({ chapters }) => (chapters.length ? REVIEW.title(told(chapters)) : REVIEW.gone);
// 审着审着被重写的章，这一次没看
export const skippedIn = ({ skipped = [] }) => (skipped.length ? REVIEW.skipped(told(skipped)) : "");
export const isUnfinished = ({ state }) => state === "stopped" || BROKE.includes(state);

// 正在审的这一次此刻在干什么。通读是一次读完整段，没有「查到第几章」这个数
export function doingOf({ step, at, chapters }) {
  if (step !== "revising" && step !== "updating") return chapters.length ? REVIEW.checking(told(chapters)) : REVIEW.running;
  return REVIEW[step](chapters.find((c) => c.id === at)?.no);
}

// 这个回答要动这张卡的图或正文：卡上正写着章时答不了。合成一章的头一下只是先写给他看，不用等
export function needsCard({ id = "", idea }, key) {
  if (idea) return key === "yes" && (idea.op !== "merge" || !!idea.merged);
  return ["fix", "text"].includes(key) || (key === "yes" && /^(rework|others|update):/.test(id));
}

// 改一条意见、合成一章没做成：原因写在那一条下面。slot 是审核那个位上最近的一件活
export function failureOf(itemId, slot) {
  if (!BROKE.includes(slot?.state) || slot.detail.item !== itemId) return "";
  return REVIEW.failed(slot.error || REVIEW.interrupted);
}
