// 派系文件是"介绍 + 若干 '## 人名' 小节"的整段文本；人物的结构化数据（id、标签、描述）由接口的 people 给，
// 这里只管从整段文本里取出介绍；改介绍走后端的 /intro 接口，不在前端拼回整份文本。
function trimBlankLines(lines) {
  let start = 0;
  let end = lines.length;
  while (start < end && !lines[start].trim()) start++;
  while (end > start && !lines[end - 1].trim()) end--;
  return lines.slice(start, end).join("\n");
}

export function introOf(text) {
  const lines = text.split(/\r\n|\r|\n/);
  const end = lines.findIndex((l) => l.startsWith("## "));
  return trimBlankLines(end < 0 ? lines : lines.slice(0, end));
}

// 人物在编辑框里的原文，也是保存时发给后端的文本
export function personText(p) {
  return [p.tags.length ? "标签：" + p.tags.join("、") : "", p.body].filter(Boolean).join("\n\n");
}

export const hasH2Line = (text) => /^## /m.test(text);
