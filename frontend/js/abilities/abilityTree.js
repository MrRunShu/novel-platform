// 能力与规则的数据操作（纯函数，不碰界面和网络）。形状见后端 storage/abilities.py：
// 体系[] → 第 1 层的项 system.items → 每项的 children 是下一层；某一层"共用"时它的项只写一遍，在 layers[i].shared_items。
// "第 level 层"：0 是体系自己的那一列，level ≥ 1 是体系的 layers[level - 1]。ids 是上面各层选中的 id（ids[0] 是体系）。
// 改动函数都直接改传进来的文档：调用方先 clone，再交给保存。

export const MAX_LAYERS = 4;
export const DEFAULT_UNIT = "级";
export const ABILITY_DOC_NAMES = ["能力与规则", "力量体系"]; // 新书叫前者，老书叫后者

export const isAbilitiesDoc = (doc) => !!doc && doc.kind === "doc" && ABILITY_DOC_NAMES.includes(doc.name);
export const clone = (doc) => JSON.parse(JSON.stringify(doc));

const newItem = (name) => ({ id: "", name, text: "", range: null, predecessor: null, children: [] });
const newSystem = (name) => ({ id: "", name, text: "", applies_to: "", layers: [], items: [] });

export function listAt(doc, ids, level) {
  if (level === 0) return doc.systems;
  const system = doc.systems.find((s) => s.id === ids[0]);
  const layer = system?.layers[level - 1];
  if (!layer) return null;
  if (level === 1) return system.items;
  if (layer.shared) return layer.shared_items;
  const parent = listAt(doc, ids, level - 1)?.find((n) => n.id === ids[level - 1]);
  return parent ? parent.children : null;
}

export const nodeAt = (doc, ids, level) => listAt(doc, ids, level)?.find((n) => n.id === ids[level]) ?? null;

// 把用户点过的 sel 对到现在的文档上：点过且还在的保留，没点过的在要看的那一层以内取第一项（让右边总有东西可看）。
export function resolve(doc, sel, viewLevel) {
  const ids = [];
  for (let level = 0; ; level++) {
    const list = listAt(doc, ids, level);
    if (!list) break;
    const pick = list.find((n) => n.id === sel[level]) ?? (level <= viewLevel ? list[0] : undefined);
    if (!pick) break;
    ids.push(pick.id);
  }
  return ids;
}

// ---- 项的增删移 ----

export function addNodes(doc, ids, level, names) {
  const list = listAt(doc, ids, level);
  if (!list) throw new Error("上一层已经不在了，请刷新页面");
  names.forEach((name) => list.push(level === 0 ? newSystem(name) : newItem(name)));
}

// 一次加了几项并要连成一串时的第二步：保存过一次才有 id，后一项以前一项为前身
export function chainTail(doc, ids, level, count) {
  const tail = listAt(doc, ids, level).slice(-count);
  tail.forEach((node, i) => {
    node.predecessor = i ? { item_id: tail[i - 1].id, note: "" } : null;
  });
}

export function unchainTail(doc, ids, level, count) {
  listAt(doc, ids, level)
    .slice(-count)
    .forEach((node) => (node.predecessor = null));
}

export function removeNode(doc, ids, level, id) {
  const list = listAt(doc, ids, level);
  const at = list.findIndex((n) => n.id === id);
  if (at < 0) return;
  list.splice(at, 1);
  list.forEach((n) => {
    if (n.predecessor?.item_id === id) n.predecessor = null; // 后端不许前身指向不存在的项
  });
}

export function moveNode(list, id, delta) {
  const from = list.findIndex((n) => n.id === id);
  const to = from + delta;
  if (from < 0 || to < 0 || to >= list.length) return false;
  list.splice(to, 0, ...list.splice(from, 1));
  return true;
}

export function reorderNode(list, fromId, toId) {
  const from = list.findIndex((n) => n.id === fromId);
  const to = list.findIndex((n) => n.id === toId);
  if (from < 0 || to < 0 || from === to) return false;
  list.splice(to, 0, ...list.splice(from, 1));
  return true;
}

// ---- 层 ----

// 体系的第 depth 层（depth 从 0 起）的所有项
function itemsAt(system, depth) {
  if (depth === 0) return system.items;
  const layer = system.layers[depth];
  if (layer?.shared) return layer.shared_items;
  return itemsAt(system, depth - 1).flatMap((i) => i.children);
}

export function addLayer(system, name, shared) {
  if (system.layers.length >= MAX_LAYERS) throw new Error(`最多 ${MAX_LAYERS} 层`);
  system.layers.push({ name, shared, shared_items: [] });
}

export function removeLayer(system, depth) {
  if (depth === 0) system.items = [];
  else itemsAt(system, depth - 1).forEach((i) => (i.children = []));
  system.layers.splice(depth);
}

// 第 depth 层现在能不能改共用：第一层不能共用；这一层和它下面都还没有项才能改（已有的项没法合并）
export function canToggleShared(system, depth) {
  if (depth < 1 || depth >= system.layers.length) return false;
  if (system.layers[depth - 1].shared) return false; // 上一层共用了，这一层只能跟着共用
  return system.layers.slice(depth).every((_, i) => itemsAt(system, depth + i).length === 0);
}

export function toggleShared(system, depth) {
  const next = !system.layers[depth].shared;
  system.layers.forEach((layer, d) => {
    if (d >= depth && (next || d === depth)) layer.shared = next; // 共用只能一路往下共用
  });
}

export function countItems(system) {
  const walk = (items) => items.reduce((n, i) => n + 1 + walk(i.children), 0);
  return walk(system.items) + system.layers.reduce((n, l) => n + walk(l.shared_items), 0);
}

// ---- 等级引用：[体系 id, 各层选中的项 id…]，选了"用数字"的项就在末尾带一个数 ----

// 等级引用对到现在的文档上的唯一一处：{ok, text, path}。ok 为假是体系或某一项被删了（引用不会因改名失效），
// 这时 text 只有解析得到的那一截；path 是各层项的 id（去掉末尾的数），能直接当"选中路径"用。
export function resolveRef(doc, ref) {
  const system = doc.systems.find((s) => s.id === ref[0]);
  if (!system) return { ok: false, text: "", path: [] };
  const names = [system.name];
  const path = [system.id];
  let last = null;
  for (let level = 1; level < ref.length; level++) {
    if (typeof ref[level] === "number") {
      if (!last?.range) return { ok: false, text: names.join(" › "), path };
      names.push(`${ref[level]} ${last.range.unit ?? DEFAULT_UNIT}`);
      break;
    }
    last = nodeAt(doc, ref.slice(0, level + 1), level);
    if (!last) return { ok: false, text: names.join(" › "), path };
    names.push(last.name);
    path.push(last.id);
  }
  return { ok: true, text: names.join(" › "), path };
}

export const refText = (doc, ref) => resolveRef(doc, ref).text;
