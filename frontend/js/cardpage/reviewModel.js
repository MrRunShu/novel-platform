// 审核页签用的纯函数：每一件归到左边哪个阶段，右边怎么按次摆。不碰页面，node 里能直接测。
import { isTip } from "../book/inbox.js";
import { isUnfinished } from "../review/model.js";
import { refId, refType } from "../ui/refs.js";

export const ALL = "*"; // 「全部阶段」

/**
 * 每一件归哪个阶段：审出来的跟着那一次审核走，别的看它说的是哪一章、哪件事；都说不上的是 ""，只摆在「全部阶段」里。
 * slot 是审核那个位上最近的一件活：改意见断了的那件报错，和它改的那一条摆在一起。
 */
export function placeItems(items, { reviews, route, slot }) {
  const ofReview = new Map(reviews.map((r) => [r.id, r.stage_id]));
  const ofPart = { chapter: new Map(route.chapters.map((c) => [c.id, c.stage_id])), step: new Map(route.steps.map((s) => [s.id, s.stage_id])), stage: new Map(route.stages.map((s) => [s.id, s.id])) };
  const byId = new Map(items.map((x) => [x.id, x]));
  const reviewOf = (item) => item.review || (slot && item.id === `job:${slot.id}` && byId.get(slot.detail.item)?.review) || "";
  return items.map((item) => {
    const review = ofReview.has(reviewOf(item)) ? reviewOf(item) : "";
    const link = item.link || "";
    return { item, review, stageId: (review ? ofReview.get(review) : ofPart[refType(link)]?.get(refId(link))) || "" };
  });
}

const todo = (placed) => placed.filter((x) => !isTip(x.item)).length;

// 审完了几次：停下的、断掉的不算
export const passed = (reviews) => reviews.filter((r) => r.state === "done").length;

/**
 * 升级以前写的那几章，后端当成审过，另给一条 why 是 old 的：它不是一次审核，不摆出来。
 * → { reviews 真审过的, old 升级以前写的章 id, fresh 还没审过的写完的章 id（后来又审到了才算；重写过、这一次跳过的不算）}
 */
export function sortReviews(all, route) {
  const reviews = all.filter((r) => r.why !== "old");
  const old = new Set(all.filter((r) => r.why === "old").flatMap((r) => r.chapters.map((c) => c.id)));
  const seen = new Set(old);
  for (const r of reviews) {
    r.chapters.forEach((c) => seen.add(c.id));
    (r.skipped || []).forEach((c) => seen.delete(c.chapter_id));
  }
  return { reviews, old, fresh: route.chapters.filter((c) => c.status === "done" && !seen.has(c.id)).map((c) => c.id) };
}

// 左边一列：每个阶段几件等他定、审过几次、是不是正在审、最近一次有没有审完
export function stageRows(stages, placed, reviews) {
  return stages.map(({ id, no, name }) => {
    const own = placed.filter((x) => x.stageId === id);
    const mine = reviews.filter((r) => r.stage_id === id);
    const last = mine.at(-1);
    return { id, no, name, todo: todo(own), tips: own.length - todo(own), times: passed(mine), running: mine.some((r) => r.state === "running"), unfinished: !!last && isUnfinished(last) };
  });
}

// 没点过哪个阶段时先看哪个：点名要看的那一次 → 正在审的 → 头一件等他定的 → 最近审过的 → 最后一个阶段。说不上归哪段的看全部
export function firstStage(stages, placed, reviews, wanted = "") {
  const review = reviews.find((r) => r.id === wanted) || reviews.find((r) => r.state === "running");
  const waiting = placed.find((x) => !x.item.whole && !isTip(x.item));
  const id = review ? review.stage_id : waiting ? waiting.stageId : (reviews.at(-1) || { stage_id: stages.at(-1)?.id }).stage_id;
  return stages.some((s) => s.id === id) ? id : ALL;
}

// 右边：不是审出来的几件在最上面，下面一次审核一组，新的在前。看全部时，不归哪一段的（homeless）、整本书的（whole）各成一组，数才对得上
export function viewOf(stageId, placed, reviews) {
  const own = placed.filter((x) => !x.item.whole);
  const here = stageId === ALL ? own : own.filter((x) => x.stageId === stageId);
  const of = (id) => here.filter((x) => x.review === id).map((x) => x.item);
  return {
    items: here.map((x) => x.item),
    loose: here.filter((x) => !x.review && x.stageId).map((x) => x.item),
    homeless: here.filter((x) => !x.review && !x.stageId).map((x) => x.item),
    whole: stageId === ALL ? placed.filter((x) => x.item.whole).map((x) => x.item) : [],
    batches: reviews.filter((r) => stageId === ALL || r.stage_id === stageId).map((review) => ({ review, items: of(review.id) })).reverse(),
  };
}

/**
 * 这一次审出来、已经不在等他定的那几条：翻旧账用。→ [{ id, text, how, state, canRestore 忽略过的建议能摆回来 }]
 * 点过「解决」的要等他看过改前改后才算完：还没完的 state 是 fixing（AI 正在改）或 fixed（改好了，等他看）。
 * waiting 是现在待处理里的编号，revising 是 AI 正照着改的几条 [{ issue_id }]。
 */
export function settledOf({ opinions, ideas }, waiting, revising) {
  const inHand = (x) => (revising.some((n) => n.issue_id === x.id) ? "fixing" : "fixed");
  const rows = [
    ...opinions.filter((x) => !waiting.has(`issue:${x.id}`)).map((x) => ({ ...x, state: x.state === "open" ? inHand(x) : x.state })),
    ...ideas.filter((x) => !waiting.has(`map:${x.id}`) && x.state !== "open").map((x) => ({ ...x, canRestore: x.state === "ignored" })),
  ];
  return rows.map(({ id, text, how, state, canRestore = false }) => ({ id, text, how, state, canRestore }));
}
