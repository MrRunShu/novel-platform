// 总览页的计算。纯函数。

// 六项任务分配归成用量条上的四段：审核算进剧情推演，章后更新算进正文写作
const GROUPS = [
  ["world", ["world"]],
  ["push", ["push", "audit"]],
  ["write", ["write", "after"]],
  ["chat", ["chat"]],
];

// by_task：{ 任务名: token 数 }（累计）→ [{ key, share: 百分之几 }]，没用过的不列。百分数加起来正好 100：余数补给小数最大的几段
export function usageShares(byTask = {}) {
  const parts = GROUPS.map(([key, tasks]) => ({ key, n: tasks.reduce((sum, t) => sum + (byTask[t] || 0), 0) })).filter((p) => p.n);
  const total = parts.reduce((sum, p) => sum + p.n, 0);
  const exact = parts.map((p) => ({ ...p, share: Math.floor((p.n / total) * 100), rest: ((p.n / total) * 100) % 1 }));
  const left = 100 - exact.reduce((sum, p) => sum + p.share, 0);
  if (exact.length) [...exact].sort((a, b) => b.rest - a.rest).slice(0, left).forEach((p) => p.share++);
  return exact.map(({ key, share }) => ({ key, share }));
}

// 目录：卷展开时把里面的卡接在后面
export const storyRows = (tree, folded) =>
  tree.flatMap((n) => (n.type === "volume" && !folded.has(n.id) ? [{ node: n }, ...n.children.map((node) => ({ node, inside: true }))] : [{ node: n }]));

export function storyCounts(tree) {
  const volumes = tree.filter((n) => n.type === "volume");
  return { volumes: volumes.length, cards: tree.length - volumes.length + volumes.reduce((n, v) => n + v.children.length, 0) };
}
