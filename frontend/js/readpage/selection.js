import { scaleOf } from "../ui/zoom.js";

const BOX = 380; // 「记为变化」小框的宽

// 选区的一端 → 原文里的下标。段是 [data-offset] 的元素，值是这一段在原文里的起点
function textIndex(node, offset) {
  const el = (node.nodeType === Node.TEXT_NODE ? node.parentElement : node).closest("[data-offset]");
  if (!el) return null;
  const upto = document.createRange();
  upto.selectNodeContents(el);
  upto.setEnd(node, offset);
  return Number(el.dataset.offset) + upto.toString().length;
}

// 读者在 article 里划中的一句：{ start, end, quote, rect }，start／end 是原文下标，首尾空白已去掉。没划、划到正文外面返回 null。
// 三击选中整段时，浏览器把终点放在下一段的开头：那一端落在段首，去掉尾部空白后就回到这一段末尾
export function selectedText(article, body) {
  const selection = window.getSelection();
  if (!article || !selection?.rangeCount || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  if (!article.contains(range.startContainer)) return null;
  let start = textIndex(range.startContainer, range.startOffset);
  // 终点落在正文外面（三击最后一段、拖到章末按钮上）：算到最后一段末尾
  const last = [...article.querySelectorAll("[data-offset]")].at(-1);
  let end = textIndex(range.endContainer, range.endOffset) ?? (last ? Number(last.dataset.offset) + last.textContent.length : null);
  if (start === null || end === null) return null;
  while (start < end && /\s/.test(body[start])) start++;
  while (end > start && /\s/.test(body[end - 1])) end--;
  return end > start ? { start, end, quote: body.slice(start, end), rect: range.getBoundingClientRect() } : null;
}

// 「记为变化」按钮和小框放在哪（main 里的排版像素）：按钮在划中那句的正上方；小框在正文右边，放不下就往左收；高到页脚为止，再长它自己滚
export function changeBoxPlace(rect, main, article) {
  const box = main.getBoundingClientRect();
  const k = scaleOf(main);
  const top = (rect.top - box.top) / k;
  const boxTop = Math.round(Math.max(72, Math.min(top - 40, main.offsetHeight - 690)));
  const beside = (article.getBoundingClientRect().right - box.left) / k + 20;
  return {
    button: { left: Math.round((rect.left + rect.width / 2 - box.left) / k), top: Math.round(Math.max(60, top - 8)) },
    panel: { left: Math.round(Math.min(beside, main.offsetWidth - BOX - 16)), top: boxTop, maxHeight: main.offsetHeight - boxTop - 52 },
  };
}
