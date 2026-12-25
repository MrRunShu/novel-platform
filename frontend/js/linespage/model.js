// 线库的取数、筛选、排序：把后端给的线和伏笔拼成页面要的样子。纯函数，node 能直接测。
//
// line：{ id, name, intro, color, closed, end_step_id, people: [名字], steps: [step] }
// step 见 layout.js，另有 event 变故、choice 选择、relations: [{ kind: "hit"｜"join"｜"spawn", line_id }]
// seed：{ id, text, line_id, planted: { chapter_id, no }, closed: { chapter_id, no } | null, planned_close: 同上 | null, closed_text }

import { lineStat } from "./layout.js";

// 一条线图上的步：自己的，加上别的线标了和它「交汇」的。后一种带 from（它归哪条线），只能看，不归这条线管。
function stepsOn(line, lines) {
  const crossing = lines
    .filter((l) => l.id !== line.id)
    .flatMap((l) => l.steps.filter((s) => (s.relations || []).some((r) => r.kind === "hit" && r.line_id === line.id)).map((s) => ({ ...s, from: l.id })));
  return [...line.steps, ...crossing];
}

// 全部的线，每条带上自己的 stat。progress 见 layout.js
export const lineViews = (lines, progress) => lines.map((line) => ({ ...line, stat: lineStat(stepsOn(line, lines), { closed: line.closed, progress }) }));

// 这一步和别的线的关系，按「现在看的是哪条线」来说：
// own 自己记的，能移除；incoming 从那条线指过来的（只有交汇的步会出现在这条线的图上）
export function relationsAt(step, viewLineId) {
  if (step.from) return [{ kind: "hit", line_id: step.from, incoming: true, own: false }];
  return (step.relations || []).filter((r) => r.line_id !== viewLineId).map((r) => ({ ...r, incoming: false, own: true }));
}

// 「关联故事线」一栏：自己记的在前，别的线指过来的在后
export function relationList(line, lines) {
  const out = line.steps.flatMap((s) => (s.relations || []).map((r) => ({ kind: r.kind, incoming: false, line_id: r.line_id, step: s })));
  const back = lines.flatMap((l) =>
    l.id === line.id ? [] : l.steps.flatMap((s) => (s.relations || []).filter((r) => r.line_id === line.id).map((r) => ({ kind: r.kind, incoming: true, line_id: l.id, step: s }))),
  );
  return [...out, ...back].map((r) => ({ ...r, line: lines.find((l) => l.id === r.line_id) })).filter((r) => r.line);
}

const words = (text) => text.trim().toLowerCase().split(/\s+/).filter(Boolean);
const has = (text, query) => words(query).every((w) => text.toLowerCase().includes(w));

// 没有步的排最前（刚建的），其余按最近写到的章；排了没写的当作最新
export function sortLines(views, oldestFirst = false) {
  const rank = (v) => v.stat.seen || Infinity;
  return [...views].sort((a, b) => {
    const empty = Number(!b.stat.steps.length) - Number(!a.stat.steps.length);
    if (empty || rank(a) === rank(b)) return empty;
    return (rank(a) < rank(b)) === oldestFirst ? -1 : 1;
  });
}

// 列表分几段：平常一段（进行中或已完结），搜索时两种一起搜、分两段
export function lineSections(views, { query = "", closed = false, oldestFirst = false } = {}) {
  const pick = (want) => sortLines(views.filter((v) => !!v.closed === want && has([v.name, v.intro, ...(v.people || [])].join(" "), query)), oldestFirst);
  const kinds = words(query).length ? [false, true] : [closed];
  return kinds.map((want) => ({ closed: want, lines: pick(want) }));
}

// ---- 伏笔 ----

const DISTANCE = [26, 92, 184]; // 两个半圆之间那串小点的宽，三档：5 章以内、30 章以内、更远
const distanceTier = (chapters) => (chapters <= 5 ? 0 : chapters <= 30 ? 1 : 2);

// state：closed 已回收｜planned 有计划没写到｜open 没计划。distance 隔了几章；passed 埋下以后又写到了多少章
export function seedState(seed, last) {
  if (seed.closed) {
    const distance = seed.closed.no - seed.planted.no;
    const tier = distanceTier(distance);
    return { state: "closed", distance, tier, width: DISTANCE[tier] };
  }
  return { state: seed.planned_close ? "planned" : "open", passed: Math.max(0, last - seed.planted.no) };
}

export const NO_LINE = "none"; // 筛选里的「无故事线」；null 是全部

// 筛选加分组。status：all｜open｜closed。lineId：null 全部、NO_LINE 无故事线、线的 id。
// 返回 { counts: { all, open, closed }（只按线筛过的数）, groups: [{ card, seeds, open }] }，组按埋下的先后
export function seedGroups(seeds, cards, { query = "", status = "all", lineId = null } = {}) {
  const pool = seeds.filter((s) => lineId === null || (s.line_id || NO_LINE) === lineId).sort((a, b) => a.planted.no - b.planted.no);
  const closed = pool.filter((s) => s.closed).length;
  const shown = pool.filter((s) => (status === "all" || (status === "closed") === !!s.closed) && has(s.text + " " + (s.closed_text || ""), query));
  const groups = [];
  for (const seed of shown) {
    const card = cards.find((c) => c.chapters && seed.planted.no >= c.chapters[0] && seed.planted.no <= c.chapters[1]) || null;
    if (!groups.length || groups.at(-1).card?.id !== card?.id) groups.push({ card, seeds: [], open: 0 });
    groups.at(-1).seeds.push(seed);
    if (!seed.closed) groups.at(-1).open++;
  }
  return { counts: { all: pool.length, open: pool.length - closed, closed }, groups };
}

// 筛选用的线，伏笔多的在前
export function linesBySeeds(lines, seeds) {
  const count = (id) => seeds.filter((s) => (s.line_id || NO_LINE) === id).length;
  return { none: count(NO_LINE), lines: lines.map((l) => ({ ...l, seeds: count(l.id) })).sort((a, b) => b.seeds - a.seeds) };
}

// 作者填的章号：只收正整数（全角数字、「第 12 章」也认）；空的返回 0，看不懂返回 NaN
export function chapterNumber(text) {
  const raw = String(text ?? "").normalize("NFKC").trim();
  if (!raw) return 0;
  const hit = raw.match(/^第?\s*(\d{1,6})\s*章?$/);
  return hit && Number(hit[1]) > 0 ? Number(hit[1]) : NaN;
}
