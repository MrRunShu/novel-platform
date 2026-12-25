// 世界模板库：大类和模板都是后端给的内容，这里只管排架和找。纯函数，不改传进来的数据。
// library：{ groups: [{ id, name, lead }], templates: [{ id, name, initial, one, groups: [大类 id], aliases: [别名], about, parts }] }
//   about：labels.js 里 ABOUT 的几栏，没有的那栏不显示；parts：{ 内置种类 | systems: { n, names: [头几条的名字] } }

// 排架：没有模板的大类不要，一份可以在几个大类里（groups 换成大类本身）。all 按大类的先后排，不重复
export function shelve({ groups, templates }) {
  const placed = templates.map((t) => ({ ...t, groups: groups.filter((g) => t.groups.includes(g.id)) }));
  const shelves = groups.map((g) => ({ ...g, items: placed.filter((t) => t.groups.some((x) => x.id === g.id)) })).filter((g) => g.items.length);
  return { groups: shelves, all: [...new Set(shelves.flatMap((g) => g.items))] };
}

// 空格隔开的几个词都要有。「和相近的不同」不算：那一栏写的多半是别的模板的名字
export function search(templates, q) {
  const words = q.toLowerCase().split(/\s+/).filter(Boolean);
  return templates.filter((t) => {
    const about = { ...t.about, differs: "" };
    const text = [t.name, t.one, ...t.aliases, ...t.groups.map((g) => g.name), ...Object.values(about)].join("\n").toLowerCase();
    return words.every((word) => text.includes(word));
  });
}

// 一共几条设定、几套力量体系
export function sizeOf({ systems, ...kinds }) {
  return { entries: Object.values(kinds).reduce((n, part) => n + part.n, 0), systems: systems.n };
}
