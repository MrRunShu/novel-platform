// 正文页的「页」：一章一页，一段没写的地方也占一页。纯函数，node 能直接测。
//
// toc（按故事先后）：[{ type: "volume", id, name, cards: [card] } | card]
// card：{ type: "card", id, name, premise, chapters: [{ id, no, card_no, title }], missing: [{ from, to }] }
//   chapters 只有写完的章。no 是全书章号；前面还有阶段没成章时后端给 null，用 card_no（卡里的第几章）
//   missing 没写的几段；只知道从第几章起时 to 为 null，还没排到第几章时两个都是 null
//
// 页：{ key, kind: "chapter"｜"gap", card, volume, chapter } 或 { …, from, to }。
// key 就是外面存的「读到哪」：章的 id，或 gap:卡的 id:第几段

const GAP = "gap:";

function cardPages(card, volume) {
  const pages = card.chapters.map((chapter) => ({ key: chapter.id, kind: "chapter", card, volume, chapter }));
  // 每一段没写的插在它后面那一章的前面；说不清在哪的排在这张卡最后。key 带编号，同一张卡能有好几段
  (card.missing || []).forEach(({ from, to }, i) => {
    const gap = { key: `${GAP}${card.id}:${i}`, kind: "gap", card, volume, from: from ?? null, to: to ?? null };
    const at = gap.from === null ? -1 : pages.findIndex((p) => (p.kind === "gap" ? p.from : p.chapter.no) > gap.from);
    pages.splice(at < 0 ? pages.length : at, 0, gap);
  });
  return pages;
}

export const flattenToc = (toc) => toc.flatMap((n) => (n.type === "volume" ? n.cards.flatMap((c) => cardPages(c, n)) : cardPages(n, null)));

// 外面存的位置 → 第几页。章删了回第一页；原来没写的那段已经写出来了，就到那张卡的最后一页
export function pageIndex(pages, key) {
  const at = pages.findIndex((p) => p.key === key);
  if (at >= 0 || !key?.startsWith(GAP)) return Math.max(0, at);
  const cardId = key.slice(GAP.length, key.lastIndexOf(":"));
  return Math.max(0, pages.findLastIndex((p) => p.card.id === cardId));
}

// 全书没写的几段，导出时要说明，连着的并成一段。有一段还不知道是第几章就返回空：列不全不如不列
export function missingRanges(pages) {
  const gaps = pages.filter((p) => p.kind === "gap");
  if (gaps.some((p) => p.from === null || p.to === null)) return [];
  const out = [];
  for (const p of gaps) {
    const range = [p.from, p.to];
    if (out.length && out.at(-1)[1] + 1 === range[0]) out.at(-1)[1] = range[1];
    else out.push(range);
  }
  return out;
}

// 目录里一张卡右边写什么：{ written, planned（null = 还不知道一共几章）}
export function cardProgress(card) {
  const missing = card.missing || [];
  const known = missing.every((m) => m.from && m.to);
  return { written: card.chapters.length, planned: known ? card.chapters.length + missing.reduce((n, m) => n + m.to - m.from + 1, 0) : null };
}

// 正文 → 一段一段，每段带它在原文里的起点（UTF-16 下标），划句子时要换算回原文。段首的空格和全角空格不显示
export function paragraphs(text) {
  return [...text.matchAll(/[^\r\n]+/g)]
    .map((m) => ({ text: m[0].trim(), offset: m.index + m[0].length - m[0].trimStart().length }))
    .filter((p) => p.text);
}
