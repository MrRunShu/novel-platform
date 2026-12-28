// 在演示页里运行，返回 JSON 字符串：[{ kind, where, el, text, over, n }]。量的是三件事：
// 1. 文字出框：文字比自己的盒子大（故意截断的不算：省略号、限行），或者整个元素伸出了会裁切的祖先。
// 2. 文字重叠：同一格里两段文字压在一起。
// 3. 多余的滚动条：能滚的容器里内容比框高，而它没有标 data-scroll（只有数量没上限的列表才许滚）。
// 演示页和真页面（tests/test_ui_app.py）都用它量。
(() => {
  const TOLERANCE = 3;
  const out = new Map();
  const label = (e) => e.tagName.toLowerCase() + "." + String(e.className.baseVal ?? e.className).slice(0, 48);
  const where = (e) => e.closest("[data-map]")?.dataset.map || e.closest(".g-case")?.querySelector("h3")?.textContent.slice(0, 24) || e.closest("dialog")?.getAttribute("aria-label") || "-";
  const add = (kind, e, over) => {
    const key = kind + "|" + where(e) + "|" + label(e);
    if (!out.has(key)) out.set(key, { kind, where: where(e), el: label(e), text: e.textContent.trim().slice(0, 24), over: Math.round(over), n: 0 });
    out.get(key).n++;
  };
  const shown = (e) => {
    const r = e.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) return false;
    const cs = getComputedStyle(e);
    return cs.visibility !== "hidden" && cs.opacity !== "0";
  };
  const hasOwnText = (e) => [...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
  // 只量元素自己的文字（不算里面的子元素）；被自己裁掉的部分不算（省略号后面的字其实没画出来）
  const textRect = (e, clipToSelf) => {
    const box = { left: Infinity, top: Infinity, right: -Infinity, bottom: -Infinity };
    for (const node of e.childNodes) {
      if (node.nodeType !== 3 || !node.textContent.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const r of range.getClientRects()) {
        box.left = Math.min(box.left, r.left);
        box.top = Math.min(box.top, r.top);
        box.right = Math.max(box.right, r.right);
        box.bottom = Math.max(box.bottom, r.bottom);
      }
    }
    if (clipToSelf) {
      const r = e.getBoundingClientRect();
      return { left: Math.max(box.left, r.left), top: Math.max(box.top, r.top), right: Math.min(box.right, r.right), bottom: Math.min(box.bottom, r.bottom) };
    }
    return box;
  };
  // 被哪个会裁切的祖先包着
  const clipper = (e) => {
    for (let a = e.parentElement; a && a !== document.body; a = a.parentElement) {
      const cs = getComputedStyle(a);
      if (/hidden|clip|auto|scroll/.test(cs.overflowX + cs.overflowY)) return a;
    }
    return null;
  };

  const root = document.querySelector("dialog[open]") || document.querySelector(".g-page, .app");
  const leaves = [];
  for (const e of root.querySelectorAll("*")) {
    if (e.closest(".g-log") || e.closest("svg") || /^(TEXTAREA|INPUT|OPTION)$/.test(e.tagName) || !shown(e) || !hasOwnText(e)) continue;
    const cs = getComputedStyle(e);
    const r = e.getBoundingClientRect();
    const clamped = cs.webkitLineClamp !== "none" || cs.textOverflow === "ellipsis";
    const t = textRect(e, clamped);
    const over = Math.max(t.right - r.right, t.bottom - r.bottom, r.left - t.left, r.top - t.top);
    if (over >= TOLERANCE && !clamped && cs.display !== "inline" && cs.display !== "contents") add("文字比自己的盒子大", e, over);
    // 图是故意比窗口宽的（靠左右移动看），可以滚的列表里的东西也本来就会伸出去
    const c = clipper(e);
    const scrolls = c && /auto|scroll/.test(getComputedStyle(c).overflowX + getComputedStyle(c).overflowY);
    if (c && !scrolls && !c.matches(".rt-view, .sr-map") && !clamped) {
      const cr = c.getBoundingClientRect();
      const cut = Math.max(t.right - cr.right, t.bottom - cr.bottom, cr.left - t.left, cr.top - t.top);
      if (cut >= TOLERANCE) add("被裁掉", e, cut);
    }
    // 比重叠用「真正画出来的那一块」：滚到看不见的行不算
    const seen = { ...t };
    for (let a = c; a; a = clipper(a)) {
      const ar = a.getBoundingClientRect();
      seen.left = Math.max(seen.left, ar.left);
      seen.top = Math.max(seen.top, ar.top);
      seen.right = Math.min(seen.right, ar.right);
      seen.bottom = Math.min(seen.bottom, ar.bottom);
    }
    if (seen.right > seen.left && seen.bottom > seen.top) leaves.push({ e, t: seen });
  }

  // 吸在顶上的小标题本来就盖着滚过它底下的行
  const stuck = (e) => {
    for (let a = e; a && a !== document.body; a = a.parentElement) if (getComputedStyle(a).position === "sticky") return a;
    return null;
  };
  // 排在同一段里的几截字是接着排的，折了行外框才交叠，不算压住
  const inline = (e) => /^inline(-block)?$/.test(getComputedStyle(e).display);
  const blockOf = (e) => (inline(e) ? blockOf(e.parentElement) : e);
  const sameFlow = (a, b) => inline(a) && inline(b) && blockOf(a) === blockOf(b);
  // 文字重叠：只比同一格里的；一个包着另一个的不算
  const groups = new Map();
  for (const leaf of leaves) {
    const box = leaf.e.closest(".rt-view, .g-box, .g-side, .g-form, .g-two, dialog") || root;
    if (!groups.has(box)) groups.set(box, []);
    groups.get(box).push(leaf);
  }
  for (const list of groups.values()) {
    for (let i = 0; i < list.length; i++) {
      for (let j = i + 1; j < list.length; j++) {
        const a = list[i];
        const b = list[j];
        if (a.e.contains(b.e) || b.e.contains(a.e) || stuck(a.e) !== stuck(b.e) || sameFlow(a.e, b.e)) continue;
        const ox = Math.min(a.t.right, b.t.right) - Math.max(a.t.left, b.t.left);
        const oy = Math.min(a.t.bottom, b.t.bottom) - Math.max(a.t.top, b.t.top);
        if (ox >= TOLERANCE && oy >= TOLERANCE) add("文字重叠", a.e, Math.min(ox, oy));
      }
    }
  }

  for (const e of root.querySelectorAll("*")) {
    if (e.closest(".g-log") || !shown(e)) continue;
    const cs = getComputedStyle(e);
    if (!/auto|scroll/.test(cs.overflowY) || e.hasAttribute("data-scroll") || e.tagName === "TEXTAREA") continue;
    if (e.scrollHeight - e.clientHeight > 1) add("固定的块出现滚动条", e, e.scrollHeight - e.clientHeight);
  }
  return JSON.stringify([...out.values()]);
})();
