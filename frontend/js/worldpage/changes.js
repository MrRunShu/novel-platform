import { refOf, refType } from "../ui/refs.js";
import { statusLabel, tileOf } from "./book.js";
import { CHANGE, PERSON, RELATION } from "./labels.js";

// 变化记录的算法：按章排、「从什么」接上一次、现在的值。纯函数。
// 一次变化 = { id, track, chapter: { id, number, name, deleted } | null（开场）, to, ended, good, status, why, quote, pending }，数组顺序 = 登记先后。
// track 说的是「哪一样东西」：item:能力、状态或资源的 id｜relation:关系 id｜text:identity 这类文字栏｜tier｜affiliation｜one（设定的一句话）
const place = (change) => (change.chapter ? change.chapter.number : 0);

// 从旧到新；同一章里按登记先后
export const byChapter = (changes) => changes.map((c, i) => [c, i]).sort((a, b) => place(a[0]) - place(b[0]) || a[1] - b[1]).map(([c]) => c);

const valueOf = (change, ended) => (change.ended ? ended : change.to || statusLabel(change.status));

/**
 * 抽屉里的一行一行，新的在上面；AI 提出的单独一组，也是新的在上面。
 * 「从什么」不是存下来的，取同一样东西上一次的「变成什么」，所以删掉中间一次，前后自动接上。
 * track 为空 = 看全部，这时开场的那些行不列（每样东西都有一行，列出来全是它们）。
 */
export function changeRows(changes, track = "", ended = CHANGE.ended) {
  const last = new Map();
  const settled = [];
  const proposed = [];
  for (const change of byChapter(changes)) {
    const row = { change, from: last.has(change.track) ? last.get(change.track) : "", to: valueOf(change, ended) };
    if (change.pending) proposed.push(row);
    else {
      last.set(change.track, row.to);
      settled.push(row);
    }
  }
  const wanted = (row) => (track ? row.change.track === track : row.change.pending || !!row.change.chapter);
  const rows = settled.filter(wanted).reverse();
  rows.forEach((row, i) => (row.sameChapter = i > 0 && place(rows[i - 1].change) === place(row.change)));
  return { rows, proposed: proposed.filter(wanted).reverse() };
}

// 一个人身上（或一条设定上）能单独看变化的东西：[{ key, label, current, kind: text｜number｜status｜state｜relation｜affiliation, value, good, status }]
export function tracksOf(book, ref) {
  if (refType(ref) === "entry") {
    const entry = book.thingOf(ref);
    return entry ? [{ key: "one", label: CHANGE.texts.one, current: book.plain(entry.one), kind: "text" }] : [];
  }
  const person = book.thingOf(ref);
  if (!person) return [];
  const words = (item) => {
    const tile = tileOf(book, item, PERSON.tile);
    if (item.column === "resource") return { label: tile.name, current: tile.value == null ? statusLabel(item.status) : `${tile.value} ${tile.unit}`.trim() };
    const current = tile.value == null ? tile.name : `${tile.name} ${tile.value} ${tile.unit}`.trim();
    return { label: item.called || !item.ref ? `${CHANGE.texts.ability} · ${item.called || tile.name}` : tile.head, current };
  };
  return [
    ...person.items.map((item) =>
      item.column === "state"
        ? { key: "item:" + item.id, label: `${CHANGE.texts.state} · ${item.called || item.name}`, current: item.name, kind: "state", good: item.good }
        : { key: "item:" + item.id, ...words(item), kind: item.value != null ? "number" : item.column === "resource" ? "status" : "text", value: item.value, status: item.status || null },
    ),
    ...person.relations.map((r) => ({ key: "relation:" + r.id, label: RELATION.with(book.nameOf(refOf("person", r.to), r.to_name)), current: r.now, kind: "relation", relation: r })),
    ...person.texts.map((t) => ({ key: "text:" + t.key, label: t.label, current: book.plain(t.text), kind: "text" })),
    // 归属的变化只能看，不能在这里添加
    { key: "affiliation", label: CHANGE.texts.affiliation, current: book.homeName(person), kind: "affiliation" },
  ];
}

export const changeTotal = (person) =>
  [...person.items, ...person.relations, ...person.texts].reduce((n, x) => n + (x.changes || 0), 0) + (person.affiliation_changes || 0);
export const proposalTotal = (person) => person.items.filter((x) => x.proposal).length;

// 选章：不打字先列最近写好的几章；打数字按章号，打字按章名
const CHAPTERS_SHOWN = 7;
export function findChapters(chapters, query) {
  const recent = [...chapters].sort((a, b) => b.number - a.number);
  const q = query.trim();
  if (!q) return recent.slice(0, CHAPTERS_SHOWN);
  const digits = q.replace(/\D/g, "");
  const exact = recent.filter((c) => String(c.number) === digits);
  const near = recent.filter((c) => String(c.number) !== digits && (digits ? String(c.number).startsWith(digits) : (c.name || "").includes(q)));
  return [...exact, ...near].slice(0, CHAPTERS_SHOWN);
}
