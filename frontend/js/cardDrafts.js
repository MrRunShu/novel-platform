// 问题卡答到一半的内容（选了哪些、填了什么、停在第几题）。卡的组件随时会被拆掉（换页面、换对话、卡折起来），
// 内容另放这里，同一张卡再出现时接着答；提交或跳过后清掉。
// 内存里一份，同时写进 sessionStorage 让刷新后还在；sessionStorage 不可用时只剩内存那份。
const PREFIX = "novel-platform.card-draft.";
const memory = new Map();

// 一张卡的标识：where 是它属于哪里（书 + 页面范围 + 站和轮次，或书 + 对话），再加上问题原文——换了一批问题就是另一张卡
export const draftKey = (where, card) => JSON.stringify([...where, card.questions.map((q) => q.question)]);

export function readDraft(key) {
  if (memory.has(key)) return memory.get(key);
  try {
    return JSON.parse(sessionStorage.getItem(PREFIX + key));
  } catch {
    return null;
  }
}

export function writeDraft(key, value) {
  const copy = JSON.parse(JSON.stringify(value));
  memory.set(key, copy);
  try {
    sessionStorage.setItem(PREFIX + key, JSON.stringify(copy));
  } catch {
    /* 刷新后找不回，不影响这一次 */
  }
}

export function dropDraft(key) {
  memory.delete(key);
  try {
    sessionStorage.removeItem(PREFIX + key);
  } catch {
    /* 同上 */
  }
}
