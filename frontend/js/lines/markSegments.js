// 章页里"线的标记"的换算，都是纯函数：片段切分、字符位置换算、选中的字能不能标，各只在这里。
// 位置口径：start / end 是章正文 body（不含标题行）原串里的下标，终点不含；段是 {text, offset}（paragraphsOf 给的）。

// 后端的位置数的是字符（码点），JS 字符串下标数的是 UTF-16：正文里有表情、生僻字时两者会错开，
// 所以标记进页面时换成 UTF-16（placeMarks），把范围存回去时换回码点（toCodePoint）。
const hasAstral = (body) => /[\ud800-\udbff]/.test(body);

function toUnit(body, cp) {
  if (!hasAstral(body)) return cp;
  let i = 0;
  for (let n = 0; n < cp && i < body.length; n++) i += body.codePointAt(i) > 0xffff ? 2 : 1;
  return i;
}

export const toCodePoint = (body, unit) => (hasAstral(body) ? Array.from(body.slice(0, unit)).length : unit);

// 接口给的标记 → {placed: 能画的（位置换成 UTF-16），stale: 位置对不上的记录条数}
export function placeMarks(body, marks) {
  const placed = marks.filter((m) => m.status !== "stale" && m.start != null).map((m) => ({ ...m, start: toUnit(body, m.start), end: toUnit(body, m.end) }));
  const stale = new Set(marks.filter((m) => m.status === "stale").map((m) => m.record_id));
  return { placed, stale: stale.size };
}

// 一段按所有标记的起止点切成片段：[{text, marks}]，marks 是盖着这一片的标记（按线序号排）；没被盖的片段 marks 为空。
// 相邻、盖着同样标记的片段并成一个。tags 是段尾的小标签：这一段碰到的每条线每个种类各一个，按线序号排。
export function markParagraph(paragraph, marks) {
  const { text, offset } = paragraph;
  const here = marks.filter((m) => m.start < offset + text.length && m.end > offset);
  const rel = (n) => Math.min(text.length, Math.max(0, n - offset));
  const cuts = [...new Set([0, text.length, ...here.flatMap((m) => [rel(m.start), rel(m.end)])])].sort((a, b) => a - b);
  const segments = [];
  for (let k = 0; k + 1 < cuts.length; k++) {
    const [from, to] = [cuts[k], cuts[k + 1]];
    const covering = here.filter((m) => rel(m.start) <= from && rel(m.end) >= to);
    const key = covering.map((m) => m.record_id + m.line_id).join();
    const last = segments[segments.length - 1];
    if (last && last.key === key) last.text += text.slice(from, to);
    else segments.push({ text: text.slice(from, to), marks: covering, key });
  }
  const seen = new Set();
  const tags = here
    .filter((m) => !seen.has(m.line_id + m.kind) && seen.add(m.line_id + m.kind))
    .map(({ line_id, line_name, serial, kind }) => ({ key: line_id + kind, line_name, serial, kind }));
  return { segments, tags };
}

// ---- 自己标：选中的字能不能标 ----

export const MARK_MIN = 6; // 和后端一致：原文最长 2000（storage/lines.py RECORD_TEXT_MAX）；最短 6 字是产品规定，只在前端检查
export const MARK_MAX = 2000;

// 选中的字数（后端按码点数，所以也按码点数）；太短或太长返回 {code, n}，合适返回 null
export function sizeProblem(text) {
  const n = Array.from(text).length;
  if (n < MARK_MIN) return { code: "short", n };
  if (n > MARK_MAX) return { code: "long", n };
  return null;
}

// 同一条线、同一种类、范围重合超过一半（占较短那个的比例）的已有标记；没有返回 undefined。marks 的位置和 span 同为 UTF-16
export function duplicateOf({ start, end }, marks, lineId, kind) {
  return marks.find((m) => {
    if (m.line_id !== lineId || m.kind !== kind) return false;
    const overlap = Math.min(end, m.end) - Math.max(start, m.start);
    return overlap > 0 && overlap * 2 >= Math.min(end - start, m.end - m.start);
  });
}
