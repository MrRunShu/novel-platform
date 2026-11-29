// 在浏览器页面里运行，返回 JSON 字符串：[{kind, el, text, over, n}]。
// 容差 8 像素：行高造成的小差别不算溢出。
// 另有几类“框被撑大、没有截断”的检测（文字块过高、列表项过高、窄栏字号过大、条目行数过多、并排被挤成上下排），阈值见下面常量。
(() => {
  const TOLERANCE = 8;
  const MAX_TEXT_BLOCK_H = 220; // 一个文字块超过这个高度（px），多半是该截断没截断
  const MAX_ROW_H = 90; // 列表项（.items__row）正常一两行，超过说明标签等把它撑高了
  const MAX_NARROW_FONT = 24; // 量过压力书：正常页面标题是 24px（h1），再大的窄栏文字（如想法预览 26px）才是字号设错了
  const NARROW_COLUMN_W = 700;
  const MAX_TOC_LINES = 3;
  const SIDE_BY_SIDE_MIN_W = 600; // 大框宽到这个程度，列表和详情应当并排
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

  // 这几类不是“伸出框外”，而是框被撑大。先收集叶子文字元素，再逐类量。
  // 不查的地方（各有原因）：
  // - 阅读页正文 .cbody__text：整章正文本来就长，要完整显示
  // - 展开的整页纲块 .block__md：用户双击展开就是要看全文
  // - 聊天面板 .chat / 气泡 .bubble：消息本来就长，且面板自己滚动
  const EXEMPT_TALL = '.cbody__text, .block__md, .chat, .bubble';
  // 只认“特意限高的小滚动/裁切框”（如能力列表 480px 滚动、纲块预览 max-height 裁切）：文字再长也不会撑开页面。
  // 整栏的大滚动容器（frame__scroll）不算：文字把整栏撑得很长、要拖滚动条才看得完，正是要报的问题
  const SMALL_SCROLLER_H = 500;
  const scrolls = (el) => {
    for (let a = el; a && a !== document.body; a = a.parentElement) {
      if (/auto|scroll|hidden|clip/.test(getComputedStyle(a).overflowY) && a.clientHeight <= SMALL_SCROLLER_H) return true;
    }
    return false;
  };
  // 叶子可能是 <span>（行内，高度不代表块高），换成最近的非行内祖先去量
  const blockOf = (el) => {
    let b = el;
    while (b.parentElement && getComputedStyle(b).display === 'inline') b = b.parentElement;
    return b;
  };
  const columnWidth = (el) => {
    // 只看三栏布局里的栏；首页、书架等整宽页面不算“窄栏”
    const col = el.closest('.frame__toc, .frame__card, .frame__chat');
    return col ? col.getBoundingClientRect().width : Infinity;
  };

  for (const e of document.querySelectorAll('body *')) {
    if (skipped(e) || e.children.length !== 0 || !e.textContent.trim()) continue;
    const r = e.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) continue;
    const cs = getComputedStyle(e);
    const b = blockOf(e);
    // 行内文字的外层容器里若还有别的文字（如整个目录），那是容器高，不是这段文字高，不量
    const ownBlock = b === e || b.textContent.trim() === e.textContent.trim();
    const h = b.getBoundingClientRect().height;
    const bcs = getComputedStyle(b);
    const clamped = cs.webkitLineClamp !== 'none' || bcs.webkitLineClamp !== 'none';

    if (ownBlock && h > MAX_TEXT_BLOCK_H && !clamped && !b.closest(EXEMPT_TALL) && !scrolls(b)) {
      add('文字块过高', b, Math.round(h));
    }
    if (parseFloat(cs.fontSize) > MAX_NARROW_FONT && !e.closest(EXEMPT_TALL) && columnWidth(e) < NARROW_COLUMN_W) {
      add('窄栏里字号过大', e, Math.round(parseFloat(cs.fontSize)));
    }
    const row = e.closest('.toc__row');
    if (row) {
      const lh = parseFloat(getComputedStyle(row).lineHeight) || parseFloat(getComputedStyle(row).fontSize) * 1.5;
      const lines = Math.round(e.getBoundingClientRect().height / lh);
      if (lines > MAX_TOC_LINES) add('条目行数过多', e, lines);
    }
  }

  for (const row of document.querySelectorAll('.items__row')) {
    const h = row.getBoundingClientRect().height;
    if (h > MAX_ROW_H) add('列表项过高', row, Math.round(h));
  }

  for (const block of document.querySelectorAll('.abil-block')) {
    const list = block.querySelector('.abil-list');
    const sum = block.querySelector('.abil-sum');
    if (!list || !sum || block.getBoundingClientRect().width < SIDE_BY_SIDE_MIN_W) continue;
    const stacked = sum.getBoundingClientRect().top - list.getBoundingClientRect().bottom;
    if (stacked >= 0) add('并排被挤成上下排', sum, Math.round(block.getBoundingClientRect().width));
  }

  const root = document.documentElement;
  if (root.scrollWidth - root.clientWidth > 1) add('整页横向滚动', document.body, root.scrollWidth - root.clientWidth);

  return JSON.stringify([...out.values()]);
})()
