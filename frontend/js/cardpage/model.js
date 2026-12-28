import { COMMON } from "../labels/base.js";
import { STAGE_ROUTE } from "../labels/stageRoute.js";
import { OTHERS_VIEW } from "../route/stageStory.js";

// 故事卡页用的纯函数：把路线图上的故事、待处理拼成页面要的样子。不碰页面，node 里能直接测。

export const GOAL = "阶段目标";
const FOLD_OVER = 30; // 超过这么多章，前面的阶段先收着

/**
 * 章节清单：一个阶段一组。story 是 route/stageStory.js 的 storyOf。
 * → [{ id, stage（没归进阶段的是 null）, chapters, from, to, last 是眼下这一组, folded 一上来收不收 }]
 * 没有章、也不是眼下这一段的，照样列出来（写着「还没写」）。
 */
export function chapterGroups(story) {
  const loose = story.chapters.filter((c) => !story.stages.some((s) => s.id === c.stageId));
  const groups = story.stages.map((stage) => ({ id: stage.id, stage, chapters: story.chapters.filter((c) => c.stageId === stage.id) }));
  if (loose.length) groups.unshift({ id: "", stage: null, chapters: loose });
  const many = story.chapters.length > FOLD_OVER;
  return groups.map((g, i) => {
    const last = i === groups.length - 1;
    return { ...g, last, from: g.chapters[0]?.no, to: g.chapters[g.chapters.length - 1]?.no, folded: many && !last };
  });
}

// 一条插曲、一件事的类型写成 KindTag 要的 [{ kind, text }]：他人视角写成「苏清月视角」
export const tagsOf = ({ kinds, viewpoint }) => kinds.map((kind) => ({ kind, text: kind === OTHERS_VIEW && viewpoint ? STAGE_ROUTE.view(viewpoint) : "" }));

// 清单里一行右边的几个记号：往目标走了一步、挂着哪几种插曲。种类重复的只留一个
export function marksOf(chapter) {
  const kinds = [...chapter.kinds, ...chapter.asides.flatMap((q) => q.kinds)];
  return [...(chapter.rise ? [GOAL] : []), ...new Set(kinds)];
}

// 「这一章写什么」那一行收着时写的几件：这一章的主要一件，加头两条插曲；只有插曲的一章就写插曲。turning 是转折点
export function pointsOf(chapter) {
  const goal = chapter.rise && !chapter.turning ? [{ kind: GOAL, text: "" }] : [];
  const main = { text: chapter.point || chapter.title, turning: chapter.turning, tags: [...goal, ...tagsOf(chapter)] };
  const asides = chapter.asides.slice(0, 2).map((q) => ({ text: q.text, turning: false, tags: tagsOf(q) }));
  return chapter.bare && asides.length ? asides : [main, ...asides];
}

// 正文拆成段：空一行是一段，和后端的分法一样（改一段、写意见都说「第几段」）
export const paragraphs = (text) => (text || "").split(/\r?\n\r?\n/).map((p) => p.trim()).filter(Boolean);
export const countWords = (text) => (text || "").replace(/\s/g, "").length;

// 整章一起改字：改过的那几段 → [{ index, before, value }]，后端只动这几段。清空的一段就是删掉
export const changedParagraphs = (before, now) => now.flatMap((value, index) => (value.trim() === before[index] ? [] : [{ index, before: before[index], value: value.trim() }]));

/**
 * 照意见改好、等他定的几段，配到正文上：→ Map 第几段 → { id 待处理的编号, after, why, count 这一件一共几段 }。
 * 待处理里只写了改前改后，所以照原文认是哪一段。
 */
export function revisionsOn(paras, items) {
  const found = new Map();
  for (const item of items.filter((x) => x.id.startsWith("rework:"))) {
    for (const d of item.diff) {
      const index = paras.indexOf(d.before.trim());
      if (index >= 0) found.set(index, { id: item.id, after: d.after, why: d.name.slice(d.name.indexOf("：") + 1), count: item.diff.length });
    }
  }
  return found;
}

// 待处理的一件右边给哪几个按钮：[{ key, text, tip, primary }]。回答和聊天里那张卡用同一套 key；
// "open" 不是回答：要细看、要填的去右边展开那张卡
function buttonsOf({ type, kind, yes, no, options, more = [], draft }) {
  if (type === "error") return [{ key: "yes", text: yes || COMMON.resume, primary: true }, ...more, ...(no ? [{ key: "no", text: no }] : [])];
  if (type === "proposal") return [{ key: "yes", text: yes || COMMON.adopt, primary: true }, ...more, { key: "no", text: no || COMMON.ignore }];
  if (type === "question" && ["issue", "tip"].includes(kind) && options) return options.map((o, i) => ({ key: o.key, text: o.text, tip: o.effect, primary: !i && o.key !== "ignore" }));
  if (type === "batch" || type === "question") return [];
  return [{ key: "open", text: draft ? "" : COMMON.see, primary: true }];
}

/**
 * 待处理（和聊天的 cards 同一份）→ 审核页签的一条一条，建议排最后。
 * → [{ id, kind, title, sub, points, link, buttons, ways 当场选的几个 [{ key, text, effect }], groups 批量的, yes, diff 改前改后,
 *      opinion 审出来的意见（能写一句让 AI 改的）就是那一件自己, waiting AI 正在动它，先别让点 }]
 */
export function inboxRows(items) {
  return items
    .map((item) => ({
      id: item.id,
      kind: item.kind,
      type: item.type,
      title: item.title || item.body,
      sub: item.title && !item.points ? item.body : "",
      points: item.points,
      link: item.link,
      buttons: buttonsOf(item),
      ways: item.type === "question" && !["issue", "tip"].includes(item.kind) ? item.options || [] : [],
      groups: item.type === "batch" ? item.groups : null,
      yes: item.yes,
      talk: !!item.talk, // 聊天里那张卡能逐项写意见
      diff: item.diff || [],
      opinion: item.can_revise ? item : null,
      waiting: !!item.can_revise && !!item.busy,
    }))
    .sort((a, b) => (a.kind === "tip") - (b.kind === "tip"));
}

/**
 * 出场的人：出场章数多的在前，主角永远第一。route 是后端那一份，world 是世界观那一份（还没读出来是空的）。
 * → [{ ref, id, name, tier, one, times, last 最近第几章, known 世界观里还有没有这个人 }]
 */
export function castOf(chapters, world) {
  const cards = new Map((world?.people || []).map((p) => [`person:${p.id}`, p]));
  const found = new Map();
  for (const c of chapters) {
    if (c.state !== "done") continue;
    for (const p of c.people) {
      const seen = found.get(p.ref) || { ref: p.ref, id: p.ref.slice(p.ref.indexOf(":") + 1), name: p.name, times: 0 };
      found.set(p.ref, { ...seen, times: seen.times + 1, last: c.no });
    }
  }
  const lead = (p) => p.tier === "lead";
  return [...found.values()]
    .map((p) => ({ ...p, known: cards.has(p.ref), tier: cards.get(p.ref)?.tier || "", one: cards.get(p.ref)?.one || "" }))
    .sort((a, b) => lead(b) - lead(a) || b.times - a.times);
}

// 这张卡里埋下的伏笔。seeds 是线库那一份（全书的），还没读出来是 undefined
export function seedsOf(chapters, seeds = []) {
  const here = new Set(chapters.map((c) => c.id));
  return seeds.filter((s) => here.has(s.planted?.chapter_id)).map((s) => ({ id: s.id, text: s.text, chapterId: s.planted.chapter_id, no: s.planted.no, closed: !!s.closed, closedNo: s.closed?.no || 0 }));
}
