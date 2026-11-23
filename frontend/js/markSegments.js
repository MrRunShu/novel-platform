// 章页里"线的标记"的换算，都是纯函数：片段切分、句子切分、范围←→句子区间、字符位置换算，各只在这里。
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

// 句子：以 。！？… 及其后的 ”」』） 收尾，换行也断；只在一个段内拆。返回 [{text, from, to}]，from / to 是段内下标
const STOPS = "。！？…";
const CLOSERS = "”」』）";

export function splitSentences(text) {
  const out = [];
  let from = 0;
  let i = 0;
  const cut = (to) => {
    out.push({ text: text.slice(from, to), from, to });
    from = i = to;
  };
  while (i < text.length) {
    if (text[i] === "\n") {
      while (text[i] === "\n") i++;
      cut(i);
    } else if (STOPS.includes(text[i])) {
      while (STOPS.includes(text[i])) i++;
      while (CLOSERS.includes(text[i])) i++;
      cut(i);
    } else i++;
  }
  if (from < text.length) cut(text.length);
  return out;
}

// 哪一段装得下这条标记：恰好一段返回它的下标；跨了几段返回 -1
export function paragraphOfMark(paragraphs, mark) {
  const hit = [];
  paragraphs.forEach((p, i) => mark.start < p.offset + p.text.length && mark.end > p.offset && hit.push(i));
  return hit.length === 1 ? hit[0] : -1;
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

// ---- 改范围：按句增减 ----

// 标记在这一段里盖着第几句到第几句 [a, b]；标记没对齐句子边界时，碰到的句子都算进来
export function sentenceRange(sentences, paragraph, mark) {
  const from = mark.start - paragraph.offset;
  const to = mark.end - paragraph.offset;
  const a = sentences.findIndex((s) => s.to > from);
  const b = sentences.findLastIndex((s) => s.from < to);
  return [Math.max(a, 0), Math.max(b, 0)];
}

// 点第 i 句：范围外的并进来（中间空着的句子一起补上，所以范围永远连着）；点范围两端的退出；点中间的、点唯一一句不变
export function toggleSentence([a, b], i) {
  if (i < a) return [i, b];
  if (i > b) return [a, i];
  if (i === a && a < b) return [a + 1, b];
  if (i === b && b > a) return [a, b - 1];
  return [a, b];
}

// 句子区间 → 正文里的位置
export const rangeBounds = (paragraph, sentences, [a, b]) => ({ start: paragraph.offset + sentences[a].from, end: paragraph.offset + sentences[b].to });
