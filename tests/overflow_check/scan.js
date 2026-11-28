// 在浏览器页面里运行，返回 JSON 字符串：[{kind, el, text, over, n}]。
// 容差 8 像素：行高造成的小差别不算溢出。
(() => {
  const TOLERANCE = 8;
  const out = new Map();
  const label = (e) => e.tagName.toLowerCase() + '.' + e.className.toString().slice(0, 40);

  const add = (kind, e, over) => {
    const key = kind + '|' + label(e);
    if (!out.has(key)) {
      out.set(key, { kind, el: label(e), text: e.textContent.trim().slice(0, 30), over, n: 0 });
    }
    const item = out.get(key);
    item.over = Math.max(item.over, over);
    item.n++;
  };

  const skipped = (e) => /sr-only|spine-add/.test(e.className.toString());

  for (const e of document.querySelectorAll('body *')) {
    if (skipped(e)) continue;
    const r = e.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) continue;
    const isTextLeaf = e.children.length === 0 && e.textContent.trim();
    if (!isTextLeaf) continue;
    const cs = getComputedStyle(e);

    // 用 Range 量文字实际占的矩形，而不是 scrollWidth/Height：后者会把 ::after 点击热区等伪元素也算进去
    const range = document.createRange();
    range.selectNodeContents(e);
    const t = range.getBoundingClientRect();
    const over = Math.max(t.right - r.right, t.bottom - r.bottom, r.left - t.left, r.top - t.top);
    const clamped = cs.webkitLineClamp !== 'none'; // 限行预览：故意只显示前几行
    if (over >= TOLERANCE && !clamped) {
      if (cs.overflow === 'visible') add('内容比自己的盒子大', e, Math.round(over));
      else if (cs.textOverflow !== 'ellipsis') add('被悄悄切掉', e, Math.round(over));
    }

    const p = e.parentElement;
    if (p && p !== document.body && getComputedStyle(p).overflow === 'visible') {
      const pr = p.getBoundingClientRect();
      const over = Math.max(r.right - pr.right, r.bottom - pr.bottom, pr.left - r.left, pr.top - r.top);
      if (over >= TOLERANCE) add('超出父盒子', e, Math.round(over));
    }
  }

  const root = document.documentElement;
  if (root.scrollWidth - root.clientWidth > 1) add('整页横向滚动', document.body, root.scrollWidth - root.clientWidth);

  return JSON.stringify([...out.values()]);
})()
