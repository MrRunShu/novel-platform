// 节点页的 ref 目前只有 world。
export const nodePath = (novelId, ref) => `/n/${encodeURIComponent(novelId)}/node/${encodeURIComponent(ref)}`;

// 后端自动写的改动说明里会带 ref（"修改了 entry:ab12"）；界面不显示 id，换成这一种对象的名称
const REF_WORD = { entry: "设定", person: "人物", system: "力量体系", card: "故事卡", chapter: "章", outline: "卷纲" };
export const hideRefs = (text) => text.replace(/\s?\b(entry|person|system|card|chapter|outline):[0-9a-z]+/g, (_, kind) => REF_WORD[kind]);

export const overviewRoute = (novelId) => `/n/${encodeURIComponent(novelId)}`;

// 线库页；open 是要一进页就展开的线 id；options.view 是列表／伏笔（list|seed）两种看法，给了就写进地址的 ?view=
export function linesPath(novelId, open = "", options = {}) {
  const query = new URLSearchParams();
  if (open) query.set("open", open);
  if (options.view) query.set("view", options.view);
  const text = query.toString();
  return `/n/${encodeURIComponent(novelId)}/lines${text ? `?${text}` : ""}`;
}

export const volumePath = (novelId, vol) => `/n/${encodeURIComponent(novelId)}/volume/${encodeURIComponent(vol)}`;

// 故事卡页的路由。卡可以不属于任何卷，地址里只有卡
export const cardRoute = (novelId, card) => `/n/${encodeURIComponent(novelId)}/card/${encodeURIComponent(card)}`;

// 新故事卡页的路由；volume 是建在哪一卷里，不给就不属于任何卷
export const newCardRoute = (novelId, volume = "") =>
  `/n/${encodeURIComponent(novelId)}/card/new${volume ? `?volume=${encodeURIComponent(volume)}` : ""}`;

export const worldRoute = (novelId) => nodePath(novelId, "world");
