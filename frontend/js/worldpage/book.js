import { refId, refOf, refType } from "../ui/refs.js";
import { HEAD, PAGE, POWER, STATUSES, TIERS } from "./labels.js";
import { itemAt, placesIn } from "./power.js";
import { plainText, splitRefs } from "./refs.js";

// 把后端给的一整份世界观变成好查的样子：按引用找东西、谁属于谁、谁手里有什么。纯函数，不改传进来的数据。
// 引用的写法：entry:设定id｜person:人物id｜system:体系id｜system:体系id/项id/项id（从第一层一路写到这一项）。
const labelOf = (list, value) => list.find((x) => x.value === value)?.label || "";
export const tierLabel = (tier) => labelOf(TIERS, tier);
export const statusLabel = (status) => labelOf(STATUSES, status);
// 没写档位的排在最后，一个菱形也不亮
export const tierRank = (tier) => (TIERS.findIndex((t) => t.value === tier) + 1 || TIERS.length + 1) - 1;
export const systemRef = (id, path = []) => refOf("system", [id, ...path].join("/"));

const MANY_ABILITIES = 6;
const MANY_RESOURCES = 6;
const MANY_LINES = 4;
const MANY_AFFILIATIONS = 3;

export function indexWorld(world) {
  const same = (a) => (b) => String(b.id) === String(a);
  const kindOf = (id) => world.kinds.find(same(id)) || null;
  const entryOf = (id) => world.entries.find(same(id)) || null;
  const personOf = (id) => world.people.find(same(id)) || null;
  const systemOf = (id) => world.systems.find(same(id)) || null;
  const thingOf = (ref) => (refType(ref) === "person" ? personOf(refId(ref)) : entryOf(refId(ref))); // 引用指的那条设定、那个人
  const factions = world.kinds.find((k) => k.builtin === "factions") || null;
  const things = world.kinds.find((k) => k.builtin === "things") || null;

  // 一处引用现在叫什么。返回 { ref, type, head, name, gone }
  function resolve(ref, oldName = "") {
    const type = refType(ref);
    const gone = { ref, type, head: PAGE.gone, name: oldName, gone: true };
    if (type === "entry") {
      const entry = entryOf(refId(ref));
      return entry ? { ref, type, head: kindOf(entry.kind_id)?.name || "", name: entry.name, gone: false } : gone;
    }
    if (type === "person") {
      const person = personOf(refId(ref));
      return person ? { ref, type, head: homeName(person), name: person.name, gone: false } : gone;
    }
    if (type === "system") {
      const [id, ...path] = refId(ref).split("/");
      const system = systemOf(id);
      if (!system) return gone;
      if (!path.length) return { ref, type, head: POWER.target + system.target, name: system.name, gone: false };
      const item = itemAt(system, path);
      return item ? { ref, type, head: system.name, name: item.name, gone: false } : { ...gone, name: oldName };
    }
    return gone;
  }
  const nameOf = (ref, oldName) => resolve(ref, oldName).name;
  const plain = (text) => plainText(text, nameOf);
  const parts = (text) => splitRefs(text).map((p) => (p.ref ? resolve(p.ref, p.name) : p));
  const homeName = (person) => entryOf(person.main_affiliation)?.name || PAGE.free;

  const entriesOf = (kindId) => world.entries.filter((e) => String(e.kind_id) === String(kindId) && !e.spare);
  const spareOf = (kindId) => world.entries.filter((e) => String(e.kind_id) === String(kindId) && e.spare);

  // 一个派系里的人：own 主要归属在这里，guest 主要归属在别处。factionId 为空 = 未分配
  function membersOf(factionId) {
    const byTier = (a, b) => tierRank(a.tier) - tierRank(b.tier);
    const home = (p) => (entryOf(p.main_affiliation) ? String(p.main_affiliation) : "");
    const own = world.people.filter((p) => home(p) === String(factionId || "")).sort(byTier);
    const guest = factionId ? world.people.filter((p) => (p.other_affiliations || []).some((id) => String(id) === String(factionId))).sort(byTier) : [];
    return { own, guest, all: [...own, ...guest] };
  }

  const pendingOf = (kind) => entriesOf(kind.id).filter((e) => e.pending).length + (kind.builtin === "factions" ? world.people.filter((p) => p.pending).length : 0);

  // 这件东西现在在谁手里
  const holdersOf = (entryId) =>
    world.people.flatMap((p) => p.items.filter((x) => x.column === "resource" && x.status !== "used" && x.ref === refOf("entry", entryId)).map((x) => ({ person: p, item: x })));
  // 力量体系的这一项上现在有谁
  const onItem = (systemId, path) =>
    world.people.flatMap((p) => p.items.filter((x) => x.column === "ability" && x.ref === systemRef(systemId, path)).map((x) => ({ person: p, item: x })));

  const nameTaken = (name, exceptRef = "") =>
    world.entries.some((e) => e.name === name && refOf("entry", e.id) !== exceptRef) || world.people.some((p) => p.name === name && refOf("person", p.id) !== exceptRef);

  return {
    world, factions, things, kindOf, entryOf, personOf, thingOf, systemOf, resolve, nameOf, plain, parts, homeName, entriesOf, spareOf, membersOf, pendingOf, holdersOf, onItem, nameTaken,
  };
}

// 世界已经有了：用着一份模板，或者从零写出来的
export const hasWorld = ({ blueprint, entries }) => !!blueprint.main || entries.length > 0;
// 蓝本这一栏写什么：模板的名字（选好还没写进来的说明白）、从零写的、还没有
export const originOf = (world) => (world.blueprint.chosen && HEAD.chosen(world.blueprint.chosen.name)) || world.blueprint.name || (hasWorld(world) ? HEAD.fromScratch : HEAD.noTemplate);

export const itemsIn = (person, column) => person.items.filter((x) => x.column === column);
export const hasManyThings = (person) =>
  itemsIn(person, "ability").length > MANY_ABILITIES ||
  itemsIn(person, "resource").length > MANY_RESOURCES ||
  person.lines.length > MANY_LINES ||
  (person.other_affiliations || []).length > MANY_AFFILIATIONS;

// 能力、状态的一项写成一句：「打冰淇淋：一分钟八支」。只写现在的样子，看不出是哪一样
export const itemText = (item) => (item.called ? `${item.called}：${item.name}` : item.name);

// 一张能力牌或资源牌上写什么。{ head, called（和 name 不一样才有）, name, value, unit, ladder: { size, at } | null, bar: 百分比 | null, gone }
export function tileOf(book, item, words) {
  const value = item.value ?? null;
  if (item.column === "resource") {
    const target = item.ref ? book.resolve(item.ref, item.name) : null;
    return { head: words.resource(statusLabel(item.status)), name: target ? target.name : item.name, value, unit: item.unit || "", ladder: null, bar: null, gone: !!target?.gone };
  }
  const called = item.called || "";
  if (!item.ref) return { head: words.own, called, name: item.name, value, unit: item.unit || "", ladder: null, bar: null, gone: false };
  const [id, ...path] = refId(item.ref).split("/");
  const system = book.systemOf(id);
  const power = system && itemAt(system, path);
  if (!power) return { head: system ? system.name : words.gone, called, name: item.name, value, unit: item.unit || "", ladder: null, bar: null, gone: true };
  const layer = system.layers[path.length - 1];
  const siblings = path.length ? columnSiblings(system, path) : [];
  const chained = value == null && siblings.length > 1 && siblings.some((x) => x.before != null);
  const range = power.range;
  return {
    head: value == null && layer.name !== system.name ? `${system.name} · ${layer.name}` : system.name,
    called: called === power.name ? "" : called,
    name: power.name,
    value,
    unit: power.unit || item.unit || "",
    ladder: chained ? { size: siblings.length, at: siblings.indexOf(power) } : null,
    bar: value != null && range ? Math.max(4, Math.min(100, Math.round(((value - range[0]) / Math.max(1, range[1] - range[0])) * 100))) : null,
    gone: false,
  };
}
const columnSiblings = (system, path) => {
  const depth = path.length - 1;
  if (system.layers[depth].shared) return system.layers[depth].items || [];
  return depth === 0 ? system.items : itemAt(system, path.slice(0, depth))?.items || [];
};

// 挑引用的单子，按组分好：[{ head, options: [{ ref, name, head, sub, range, unit }] }]
// mode：text 文字里｜relation 条目的关联｜affiliation 归属｜resource 资源｜ability 能力。exclude：不列的引用
export function pickGroups(book, mode, exclude = []) {
  const { world } = book;
  const entries = (kind) => book.entriesOf(kind.id).map((e) => ({ ref: refOf("entry", e.id), name: e.name, head: kind.name, sub: book.plain(e.one) }));
  const powers = (system) => ({
    key: "system:" + system.id,
    system: system.name,
    options: placesIn(system).map(({ item, path }) => ({
      ref: systemRef(system.id, path), name: item.name, head: system.name, range: item.range || null, unit: item.unit || "",
      sub: item.range ? `${item.range[0]}–${item.range[1]}${item.unit || ""}` : path.length > 1 ? itemAt(system, path.slice(0, -1)).name : "",
    })),
  });
  let groups;
  if (mode === "affiliation" || mode === "resource") {
    const kind = mode === "affiliation" ? book.factions : book.things;
    groups = kind ? [{ key: "k" + kind.id, head: kind.name, options: entries(kind) }] : [];
  } else if (mode === "ability") groups = world.systems.map(powers);
  else {
    groups = [
      ...world.kinds.map((k) => ({ key: "k" + k.id, head: k.name, options: entries(k) })),
      { key: "people", people: true, options: world.people.map((p) => ({ ref: refOf("person", p.id), name: p.name, head: book.homeName(p), sub: tierLabel(p.tier) })) },
      ...world.systems.map(powers),
    ];
  }
  return groups.map((g) => ({ ...g, options: g.options.filter((o) => !exclude.includes(o.ref)) })).filter((g) => g.options.length);
}

// 一类里条数多了换小一点的卡：大卡 → 中卡 → 小签（带搜索）
const MEDIUM_OVER = 5;
export const SMALL_OVER = 12;
export const densityOf = (count, adding) => (count > SMALL_OVER ? "sm" : count > MEDIUM_OVER || adding ? "md" : "");
