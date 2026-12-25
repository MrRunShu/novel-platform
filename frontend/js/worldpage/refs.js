// 文字里的引用：存成 [[种类:id|当时的名字]]。显示时按 id 取现在的名字，改名不用全书替换；
// 指的东西没了，就用当时的名字，并标成「已删除」。纯函数。
const TOKEN = /\[\[([^\]|]+)\|([^\]]*)\]\]/g;

// 名字里不能带 ] 和 |，不然读回来会断
export const refToken = (ref, name) => `[[${ref}|${String(name).replace(/[\]|]/g, " ")}]]`;

// "住在[[entry:3|灰石镇]]。" → [{ text }, { ref, name }, { text }]
export function splitRefs(text) {
  const parts = [];
  let at = 0;
  for (const hit of String(text || "").matchAll(TOKEN)) {
    if (hit.index > at) parts.push({ text: text.slice(at, hit.index) });
    parts.push({ ref: hit[1], name: hit[2] });
    at = hit.index + hit[0].length;
  }
  if (at < String(text || "").length) parts.push({ text: text.slice(at) });
  return parts;
}

// 换成平常的文字（卡面、搜索用）。nameOf：(ref, 当时的名字) => 现在的名字
export const plainText = (text, nameOf) => splitRefs(text).map((p) => (p.ref ? nameOf(p.ref, p.name) : p.text)).join("");
