import { LOOKS, NEW, PAGE, SHEET, TIERS } from "./labels.js";
import { columnOf } from "./power.js";

// 七种新建共用一张填写卡（DraftForm），不同的只有下面这张表：有哪几栏、写给谁看的例子、填好以后怎么交出去。
// 一栏 = { key, label, hint, placeholder（这三样在 labels.js 的 NEW）, type: "text"（一行）｜"ref"（能插引用）｜"pick"（几选一）, required, span（占 6 格里的几格）,
//          options, warn(草稿)：填错或提醒的一句，block：有 warn 就不能创建 }
const text = (key, copy, more) => ({ key, type: "text", span: 2, ...copy, ...more });
const rich = (key, copy, more) => ({ key, type: "ref", span: 6, ...copy, ...more });
const pick = (key, copy, options, more) => ({ key, type: "pick", span: 6, options, ...copy, ...more });
const required = { required: true };
const lines = (one) => (one ? [one] : []);
const list = (words) => words.split(/[、，,]/).map((t) => t.trim()).filter(Boolean);
const whole = (v) => /^\d+$/.test(v.trim());
// 名字这一栏：重名的，设定和人只提醒，同一套体系里、种类之间要拦
const nameField = (copy, taken, more) => text("name", copy, { ...required, warn: (d) => taken(d.name.trim()) && PAGE.duplicate, ...more });

const FORMS = {
  entry: ({ book, kind }) => ({
    ...NEW.entry,
    where: NEW.entry.where(kind.name),
    start: { name: "", when: "", one: "", rule: "" },
    fields: [
      nameField(NEW.name, book.nameTaken),
      ...(kind.look === "era" ? [text("when", { label: SHEET.when, hint: SHEET.whenHint })] : []),
      rich("one", NEW.entry.one, required),
      rich("rule", NEW.entry.rule),
    ],
    body: (d) => ({ kind_id: kind.id, name: d.name, one: d.one, when: d.when, rules: lines(d.rule), tags: [] }),
    action: "createEntry",
  }),
  faction: ({ book }) => ({
    ...NEW.faction,
    start: { name: "", one: "", tags: "", rule: "" },
    fields: [nameField(NEW.name, book.nameTaken), rich("one", NEW.faction.one, required), text("tags", NEW.faction.tags, { span: 6 }), rich("rule", NEW.faction.rule)],
    body: (d) => ({ kind_id: book.factions.id, name: d.name, one: d.one, when: "", rules: lines(d.rule), tags: list(d.tags) }),
    action: "createEntry",
  }),
  person: ({ book, home }) => ({
    ...NEW.person,
    where: (d) => NEW.person.where(book.entryOf(d.home)?.name || PAGE.free),
    start: { name: "", tier: "minor", home: home === FREE ? "" : home, one: "" },
    fields: [
      nameField(NEW.name, book.nameTaken),
      pick("tier", NEW.person.tier, TIERS, { ...required, span: 4 }),
      pick("home", NEW.person.home, [...book.entriesOf(book.factions.id).map((e) => ({ value: e.id, label: e.name })), { value: "", label: PAGE.free }]),
      rich("one", NEW.person.one, required),
    ],
    body: (d) => ({ name: d.name, tier: d.tier, one: d.one, main_affiliation: d.home || null }),
    action: "createPerson",
  }),
  system: ({ book, editing }) => ({
    ...NEW.system,
    start: { name: "", target: "", layer: "", text: "" },
    fields: [
      nameField(NEW.system.name, (name) => book.world.systems.some((s) => s.name === name && s.id !== editing)),
      text("target", NEW.system.target, required),
      text("layer", NEW.system.layer, required),
      rich("text", NEW.system.text),
    ],
    body: (d) => ({ id: null, name: d.name, target: d.target, text: d.text, layers: [{ name: d.layer, shared: false }], items: [] }),
  }),
  layer: ({ system }) => ({
    ...NEW.layer,
    where: NEW.layer.where(system.name, system.layers.length + 1),
    narrow: true,
    start: { name: "", shared: false },
    fields: [
      nameField(NEW.layer.name, (name) => system.layers.some((l) => l.name === name), { span: 6, block: true }),
      pick("shared", NEW.layer.how, [{ value: false, label: NEW.layer.each.label }, { value: true, label: NEW.layer.shared.label }], { warn: (d) => NEW.layer[d.shared ? "shared" : "each"].note }),
    ],
  }),
  // editing：正在改的那一项的 id，重名和「前身」都不算它自己
  item: ({ system, path, depth, editing }) => {
    const layer = system.layers[depth];
    const column = (columnOf(system, path, depth) || []).filter((x) => x.id !== editing);
    const half = (d) => (d.from.trim() || d.to.trim()) && !(whole(d.from) && whole(d.to));
    return {
      ...NEW.item,
      where: NEW.item.where(layer.name) + (layer.shared ? NEW.item.whereShared : ""),
      start: { name: "", from: "", to: "", unit: "", before: "", text: "" },
      fields: [
        nameField(NEW.name, (name) => column.some((x) => x.name === name), { block: true }),
        text("from", NEW.item.from, { span: 1 }),
        text("to", NEW.item.to, { span: 1, block: true, warn: (d) => half(d) && NEW.item.rangeBad }),
        text("unit", NEW.item.unit),
        pick("before", NEW.item.before, [{ value: "", label: NEW.item.noBefore }, ...column.map((x) => ({ value: x.id, label: x.name }))]),
        rich("text", NEW.item.text),
      ],
      item: (d) => ({ id: null, name: d.name, text: d.text, range: d.from ? [Number(d.from), Number(d.to)] : null, unit: d.unit, before: d.before || null, later: "" }),
    };
  },
  kind: ({ book }) => ({
    ...NEW.kind,
    start: { name: "", lead: "", look: "thing" },
    fields: [
      nameField(NEW.kind.name, (name) => book.world.kinds.some((k) => k.name === name), { block: true }),
      text("lead", NEW.kind.what, { ...required, span: 4 }),
      pick("look", NEW.kind.look, LOOKS),
    ],
    body: (d) => ({ name: d.name, lead: d.lead, look: d.look }),
  }),
};

export const FREE = "free"; // 「未分配」那一匣的键
// 填到一半的字记在哪。home 是它将来落在哪：条目是种类的 id，人物是派系的 id 或 FREE，层和项是体系里的哪一列
export const draftKey = (type, home = "") => `new:${type}/${home}`;
export const newForm = (type, about) => ({ type, keep: draftKey(type, about.home), ...FORMS[type](about) });

// 草稿里的文字去掉头尾空白再交出去
export const trimDraft = (draft) => Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, typeof v === "string" ? v.trim() : v]));

// 还差什么：必填没填的，和写错了要拦的。没有就是空字
export function draftProblem(fields, draft) {
  const missing = PAGE.missing(...fields.map((f) => f.required && typeof draft[f.key] === "string" && !draft[f.key].trim() && f.label));
  if (missing) return missing;
  const wrong = fields.find((f) => f.block && f.warn?.(draft));
  return wrong ? wrong.warn(draft) : "";
}
