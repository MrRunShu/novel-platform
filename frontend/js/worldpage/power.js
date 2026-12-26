// 力量体系：一套体系是一棵按层展开的树。纯函数，改动都返回新的一份，不动原来的。
// system = { id, name, target, text, layers: [{ name, shared, items }], items: [项] }
// 项 = { id, name, text, range: [从, 到] | null, unit, before（同一列里前身的 id）, later, items: [下一层的项] }
// 共用的层：它的项只写一份，放在 layer.items，上一层每一项下面都是它。
// path = 从第一层起选中的项的 id。新建的项、体系没有 id（由后端给）。
export const MAX_LAYERS = 4;

// 第 depth 层的一列；上一层还没选中时是 null
export function columnOf(system, path, depth) {
  const layer = system.layers[depth];
  if (!layer) return null;
  if (depth > 0 && path[depth - 1] == null) return null;
  if (layer.shared) return layer.items || [];
  if (depth === 0) return system.items || [];
  const parent = itemAt(system, path.slice(0, depth));
  return parent ? parent.items || [] : null;
}

export function itemAt(system, path) {
  if (!path.length) return null;
  return (columnOf(system, path, path.length - 1) || []).find((x) => x.id === path[path.length - 1]) || null;
}

// 还没选到底的，一路接着看第一项：一打开就看得见下面几层写了什么
export function opened(system, path) {
  const out = [...path];
  while (out.length < system.layers.length) {
    const first = (columnOf(system, out, out.length) || [])[0];
    if (!first) break;
    out.push(first.id);
  }
  return out;
}

// 能挑给人用的项，路径都是完整的。共用层要跟着上一层选中的走，所以每个上一层的项各列一次
export function placesIn(system) {
  const out = [];
  const walk = (path, depth) =>
    (columnOf(system, path, depth) || []).forEach((item) => {
      out.push({ item, path: [...path, item.id], depth });
      if (depth + 1 < system.layers.length) walk([...path, item.id], depth + 1);
    });
  walk([], 0);
  return out;
}

// 换掉某一列
function withColumn(system, path, depth, change) {
  const layer = system.layers[depth];
  if (layer.shared) return { ...system, layers: system.layers.map((l, i) => (i === depth ? { ...l, items: change(l.items || []) } : l)) };
  if (depth === 0) return { ...system, items: change(system.items || []) };
  const parentId = path[depth - 1];
  return withColumn(system, path, depth - 1, (items) => items.map((x) => (x.id === parentId ? { ...x, items: change(x.items || []) } : x)));
}

export const addItem = (system, path, depth, item) => withColumn(system, path, depth, (items) => [...items, { ...item, items: [] }]);
export const changeItem = (system, path, fields) =>
  withColumn(system, path, path.length - 1, (items) => items.map((x) => (x.id === path[path.length - 1] ? { ...x, ...fields } : x)));
// 删一项：别的项的「前身」指着它的，一起清掉
export const removeItem = (system, path) => {
  const id = path[path.length - 1];
  return withColumn(system, path, path.length - 1, (items) => items.filter((x) => x.id !== id).map((x) => (x.before === id ? { ...x, before: null } : x)));
};

export const addLayer = (system, name, shared) => ({ ...system, layers: [...system.layers, shared ? { name, shared: true, items: [] } : { name, shared: false }] });
export const renameLayer = (system, depth, name) => ({ ...system, layers: system.layers.map((l, i) => (i === depth ? { ...l, name } : l)) });

const cutBelow = (items, left) => (items || []).map((x) => ({ ...x, items: left > 1 ? cutBelow(x.items, left - 1) : [] }));
// 删一层：它右边的层挂在它下面，一起没
export const removeLayer = (system, depth) => ({
  ...system,
  layers: system.layers.slice(0, depth).map((l) => (l.shared ? { ...l, items: cutBelow(l.items, 1) } : l)),
  items: cutBelow(system.items, depth),
});

// 设为共用：拿眼前这一列当那一份。改回各写各的：上一层每一项下面各抄一份，内容不丢
export function toggleShared(system, path, depth) {
  const layer = system.layers[depth];
  if (!layer.shared) {
    const items = columnOf(system, path, depth) || [];
    return { ...system, layers: system.layers.map((l, i) => (i === depth ? { ...l, shared: true, items } : l)) };
  }
  const copy = (item) => ({ ...item, items: layer.items || [] });
  const layers = system.layers.map((l, i) => (i === depth ? { name: l.name, shared: false } : i === depth - 1 && l.shared ? { ...l, items: (l.items || []).map(copy) } : l));
  const down = (items, at) => (items || []).map((x) => (at === depth - 1 ? copy(x) : { ...x, items: down(x.items, at + 1) }));
  return { ...system, layers, items: down(system.items, 0) };
}
