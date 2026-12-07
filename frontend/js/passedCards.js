// 末尾的卡过去了没有（规则见 flowRows.js）。聊天记录里那句话上有一份记录（后端存，灰字从它画），但它只认得那一个对话；这里补两样：
// shown：这次页面会话里摆出来过、还没处理的卡。作者换到别的页面发话时，它们也跟着那句话过去。
// 过去了的 key：记进 localStorage，换对话、刷新后也不再画成卡。localStorage 不可用时只剩聊天记录那一份。
const PREFIX = "novel-platform.passed-cards.";
const KEEP = 500;
const shown = new Map(); // novelId -> Map(key -> 记录)
const shownOf = (novelId) => shown.get(novelId) ?? shown.set(novelId, new Map()).get(novelId);

export function passedKeys(novelId) {
  try {
    return new Set(JSON.parse(localStorage.getItem(PREFIX + novelId)) ?? []);
  } catch {
    return new Set();
  }
}

// before、now：同一页末尾先后两次摆着的卡的记录。从中消失的是处理掉了
export function track(novelId, now, before) {
  const cards = shownOf(novelId);
  before.forEach((r) => cards.delete(r.key));
  now.forEach((r) => cards.set(r.key, r));
}

export const shownCards = (novelId) => [...shownOf(novelId).values()];

// passed 为假：那句话被服务器拒绝了，卡要回来
export function setPassed(novelId, records, passed = true) {
  const keys = passedKeys(novelId);
  const cards = shownOf(novelId);
  for (const r of records) {
    if (passed) {
      keys.add(r.key);
      cards.delete(r.key);
    } else {
      keys.delete(r.key);
      cards.set(r.key, r);
    }
  }
  try {
    localStorage.setItem(PREFIX + novelId, JSON.stringify([...keys].slice(-KEEP)));
  } catch {
    /* 换对话后卡会再出现，不影响这一次 */
  }
}
