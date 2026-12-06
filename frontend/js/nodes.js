import { findCardVolume } from "./cardVolume.js";

// 节点页的 ref：world、doc:<设定id>、faction:<派系id>、person:<人物id>，和 category:<类别名>（最后一种只在前端用）。
// ref 里有冒号，进路径前要编码。
export const nodePath = (novelId, ref) => `/n/${encodeURIComponent(novelId)}/node/${encodeURIComponent(ref)}`;

export const objectRef = (kind, id) => `${kind}:${id}`;

// ref 是路由已经解过一次码的：不能再解码。认不得的（旧链接里按名字的 ref 会被当成找不到的 id）由页面回退
export function parseNodeRef(ref) {
  if (ref === "world") return { kind: "world" };
  const [kind, ...rest] = ref.split(":");
  const tail = rest.join(":");
  if (kind === "category") return { kind, name: tail };
  if (kind === "doc" || kind === "faction" || kind === "person") return { kind, id: tail };
  return { kind: "unknown" };
}

// 后端自动写的改动说明里会带 ref（"修改了 doc:ab12"）；界面不显示 id，换成这一种对象的名称
const REF_WORD = { doc: "设定", faction: "派系", person: "人物", card: "故事卡", chapter: "章", outline: "卷纲" };
export const hideRefs = (text) => text.replace(/\s?\b(doc|faction|person|card|chapter|outline):[0-9a-z]+/g, (_, kind) => REF_WORD[kind]);

export const overviewRoute = (novelId) => `/n/${encodeURIComponent(novelId)}`;

// 线库页；open 是要一进页就展开的线 id；options.view 是列表／阶段／伏笔（list|stage|seed）三种看法，给了就写进地址的 ?view=
export function linesPath(novelId, open = "", options = {}) {
  const query = new URLSearchParams();
  if (open) query.set("open", open);
  if (options.view) query.set("view", options.view);
  const text = query.toString();
  return `/n/${encodeURIComponent(novelId)}/lines${text ? `?${text}` : ""}`;
}

export const volumePath = (novelId, vol) => `/n/${encodeURIComponent(novelId)}/volume/${encodeURIComponent(vol)}`;

// 故事卡页的路由；card 是卡 id，或 "new"（新增故事卡）
export const cardRoute = (novelId, vol, card) =>
  `/n/${encodeURIComponent(novelId)}/card/${encodeURIComponent(vol)}/${encodeURIComponent(card)}`;

// 这张卡没有可写的章时统一的一句话（卡页空状态、地址里的 chapter=new）；后端的"下一步"卡、聊天提示是同一句（flow/next_step.py）
export const NO_PLANNED_TEXT = '这张卡还没有待写的章。点"＋ 加一章"，在聚焦模式里填好"本章任务"和"章末情形"，再写这一章。';

export const IDEA_MAX = 2000; // 和"本章要求"输入框的上限一致：地址里带过去的不能比输入框能写的更长

// 写章动作（确认卡主按钮、聊天的 open_write）的统一落点：到卡页，卡页看到 chapter=new 就自动开始写下一章。
// cardRef 是 card:<卡id>，路由里还要卷 id，所以要先查；卡找不到时返回 null。
// idea 是这一章的要求，随地址带过去，卡页读完就从地址里去掉。
export async function writeRoute(novelId, cardRef, idea = "") {
  const [kind, cardId] = cardRef.split(":");
  const vol = kind === "card" && cardId ? await findCardVolume(novelId, cardId) : null;
  if (!vol) return null;
  const query = new URLSearchParams({ chapter: "new", ...(idea ? { idea: idea.slice(0, IDEA_MAX) } : {}) });
  return `${cardRoute(novelId, vol, cardId)}?${query}`;
}

// 点人物状态、资源的等级跳到"能力与规则"那份设定，带上引用路径（体系 id,项 id,…，末尾可以是数）；页面据此圈出那一级
export const abilityPath = (novelId, docId, ref) => `${nodePath(novelId, objectRef("doc", docId))}?path=${ref.map((x) => encodeURIComponent(x)).join(",")}`;

// abilityPath 的逆：地址里的 path -> 引用数组（纯数字的段还原成数）；没有或为空返回 null
export const parseAbilityRef = (text) => {
  const parts = String(text ?? "").split(",").filter(Boolean);
  return parts.length ? parts.map((p) => (/^\d+(\.\d+)?$/.test(p) && p.length < 32 ? Number(p) : p)) : null;
};

export const worldRoute = (novelId) => nodePath(novelId, "world");

// 后端给的下一步动作（总览横幅、聊天确认卡）对应的前端路由；没有目标或认不得的动作（dismiss 等）返回 null
export async function actionRoute({ action, target }, novelId) {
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
