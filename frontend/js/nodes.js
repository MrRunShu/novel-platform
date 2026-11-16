// 节点页的 ref：world、doc:<设定名>、person:<派系名>:<人名>、category:<类别名>（最后一种只在前端用）。
// ref 里有冒号，进路径前要编码。
export const nodePath = (novelId, ref) => `/n/${encodeURIComponent(novelId)}/node/${encodeURIComponent(ref)}`;

// ref 是路由已经解过一次码的（或后端给的原文）：不能再解码，否则名字里本来就有的 % 会被弄坏（「100%41」变成「100A」）
export function parseNodeRef(ref) {
  if (ref === "world") return { kind: "world" };
  const [kind, ...rest] = ref.split(":");
  const tail = rest.join(":");
  if (kind === "doc" || kind === "category") return { kind, name: tail };
  if (kind === "person") {
    const [faction, ...name] = rest; // 人名里允许有冒号，只切第一个，和后端一致
    return { kind, faction, name: name.join(":") };
  }
  return { kind: "unknown" };
}

// 节点 ref 给人看的名字：设定、类别、人物都取最后的名字
export const refName = (ref) => parseNodeRef(ref).name ?? ref;

export const volumePath = (novelId, vol) => `/n/${encodeURIComponent(novelId)}/volume/${encodeURIComponent(vol)}`;

// 故事卡页的路由；card 是编号，或 "new"（新增故事卡）
export const cardRoute = (novelId, vol, card) =>
  `/n/${encodeURIComponent(novelId)}/card/${encodeURIComponent(vol)}/${encodeURIComponent(card)}`;

// 故事卡 ref（card:<卷号>:<编号>）对应的页面路由
function cardPath(novelId, ref) {
  const [, vol, card] = ref.split(":");
  return cardRoute(novelId, vol, card);
}

export const IDEA_MAX = 2000; // 和"本章要求"输入框的上限一致：地址里带过去的不能比输入框能写的更长

// 写章动作（确认卡主按钮、聊天的 open_write）的统一落点：到卡页，卡页看到 chapter=new 就自动开始写下一章。
// idea 是这一章的要求，随地址带过去，卡页读完就从地址里去掉。
export function writeRoute(novelId, cardRef, idea = "") {
  const query = new URLSearchParams({ chapter: "new", ...(idea ? { idea: idea.slice(0, IDEA_MAX) } : {}) });
  return `${cardPath(novelId, cardRef)}?${query}`;
}

export const worldRoute = (novelId) => nodePath(novelId, "world");

// 后端给的下一步动作（总览横幅、聊天确认卡）对应的前端路由；没有目标或认不得的动作（dismiss 等）返回 null
export function actionRoute({ action, target }, novelId) {
  switch (action) {
    case "goto":
      return target?.replace(/^#/, "") || null; // 后端给的是 "#/n/..."，router 要不带 # 的
    case "write_chapter":
      return target ? writeRoute(novelId, target) : null;
    case "start_worldbuild":
      return worldRoute(novelId);
    default:
      return null;
  }
}

// 文档列表按类别分组，类别名和顺序都来自后端
export function groupByCategory(docs) {
  const byName = new Map();
  for (const d of docs) {
    if (!byName.has(d.category)) byName.set(d.category, []);
    byName.get(d.category).push(d);
  }
  return [...byName].map(([name, items]) => ({ name, items }));
}
