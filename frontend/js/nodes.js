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

// 这张卡没有可写的章时统一的一句话（卡页空状态、地址里的 chapter=new）；后端的总览建议、聊天提示是同一句（next_step.py）
export const NO_PLANNED_TEXT = '这张卡还没有待写的章。点"＋ 加一章"，在聚焦模式里填好"本章功能"和"章末情形"，再写这一章。';

export const IDEA_MAX = 2000; // 和"本章要求"输入框的上限一致：地址里带过去的不能比输入框能写的更长

// 写章动作（确认卡主按钮、聊天的 open_write）的统一落点：到卡页，卡页看到 chapter=new 就自动开始写下一章。
// cardRef 是 card:<卡id>；不是卡的引用返回 null。
// idea 是这一章的要求，随地址带过去，卡页读完就从地址里去掉。
export function writeRoute(novelId, cardRef, idea = "") {
  const [kind, cardId] = cardRef.split(":");
  if (kind !== "card" || !cardId) return null;
  const query = new URLSearchParams({ chapter: "new", ...(idea ? { idea: idea.slice(0, IDEA_MAX) } : {}) });
  return `${cardRoute(novelId, cardId)}?${query}`;
}

export const worldRoute = (novelId) => nodePath(novelId, "world");

// 后端给的下一步动作（总览横幅、聊天确认卡）对应的前端路由；没有目标或认不得的动作（dismiss 等）返回 null
export async function actionRoute({ action, target }, novelId) {
  switch (action) {
    case "goto":
      return target?.replace(/^#/, "") || null; // 后端给的是 "#/n/..."，router 要不带 # 的
    case "write_chapter":
      return target ? writeRoute(novelId, target) : null;
    default:
      return null;
  }
}
