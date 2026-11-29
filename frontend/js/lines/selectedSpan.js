// 章正文里用户选中的字 → 章正文（不含标题行）里的范围。唯一碰 DOM 选区的地方，换算和检查在 markSegments.js。
// article 里每个 .cbody__p 对应 paragraphs 的同一下标；段尾的线名小标签（.mtag）和光标不是正文，不数。

// 一个选区端点在这一段文字里的下标：点在段前算 0，段后算整段长
function offsetIn(p, node, offset) {
  const whole = document.createRange();
  whole.selectNodeContents(p);
  const where = whole.comparePoint(node, offset);
  if (where < 0) return 0;
  const upto = document.createRange();
  upto.setStart(p, 0);
  if (where > 0) upto.setEnd(p, p.childNodes.length);
  else upto.setEnd(node, offset);
  const piece = upto.cloneContents();
  piece.querySelectorAll(".mtag, .caret").forEach((n) => n.remove());
  return piece.textContent.length;
}

// 返回 {start, end, text, anchor: {left, top, bottom}（屏幕像素，弹层贴着它）}；没选字、选到了正文外面、选的全是空白时返回 null。
// start / end 是 UTF-16 下标，已去掉首尾空白，终点不含；可以跨段，两段之间的空行也在范围里。
export function selectedSpan(article, paragraphs, body) {
  const sel = window.getSelection?.();
  if (!sel || sel.rangeCount === 0 || sel.isCollapsed) return null;
  const range = sel.getRangeAt(0);
  if (!article.contains(range.commonAncestorContainer)) return null;
  const hit = [...article.querySelectorAll(".cbody__p")].map((p, i) => [p, i]).filter(([p]) => range.intersectsNode(p));
  if (!hit.length) return null;
  const [first, firstAt] = hit[0];
  const [last, lastAt] = hit[hit.length - 1];
  let start = paragraphs[firstAt].offset + offsetIn(first, range.startContainer, range.startOffset);
  let end = paragraphs[lastAt].offset + offsetIn(last, range.endContainer, range.endOffset);
  while (start < end && /\s/.test(body[start])) start++;
  while (end > start && /\s/.test(body[end - 1])) end--;
  if (end <= start) return null;
  const box = range.getBoundingClientRect();
  return { start, end, text: body.slice(start, end), anchor: { left: box.left, top: box.top, bottom: box.bottom } };
}
