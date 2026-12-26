// 世界观页里不碰页面的纯函数：引用、变化怎么接、力量体系的改动、按引用找东西。
import assert from "node:assert/strict";
import { test } from "node:test";
import { densityOf, hasManyThings, indexWorld, pickGroups, tileOf, tierRank } from "../../frontend/js/worldpage/book.js";
import { changeRows, findChapters, tracksOf } from "../../frontend/js/worldpage/changes.js";
import { PERSON } from "../../frontend/js/worldpage/labels.js";
import { draftProblem, newForm } from "../../frontend/js/worldpage/newForms.js";
import { addItem, addLayer, changeItem, columnOf, itemAt, opened, placesIn, removeItem, removeLayer, toggleShared } from "../../frontend/js/worldpage/power.js";
import { plainText, refToken, splitRefs } from "../../frontend/js/worldpage/refs.js";
import { normal } from "../ui_gallery_worldvolume/worldData.js";

const chapter = (number) => ({ id: "c" + number, number, name: "", deleted: false });
const change = (id, track, n, to, more = {}) => ({ id, track, chapter: n ? chapter(n) : null, to, ended: false, pending: false, ...more });

test("引用：拆开、换成现在的名字；名字里的 ] 和 | 不会把标记弄断", () => {
  const text = `住在${refToken("entry:3", "灰|石]镇")}。`;
  assert.deepEqual(splitRefs(text), [{ text: "住在" }, { ref: "entry:3", name: "灰 石 镇" }, { text: "。" }]);
  assert.equal(plainText(text, () => "新名字"), "住在新名字。");
  assert.deepEqual(splitRefs(""), []);
});

test("变化：按章排不按登记先后，「从什么」接上一次，新的在上面", () => {
  const list = [change(1, "a", 0, "42"), change(2, "a", 9, "90"), change(3, "a", 5, "60"), change(4, "b", 5, "别的")];
  const { rows } = changeRows(list, "a");
  assert.deepEqual(rows.map((r) => [r.from, r.to]), [["60", "90"], ["42", "60"], ["", "42"]]);
  // 删掉中间一次，前后自动接上
  assert.deepEqual(changeRows(list.filter((c) => c.id !== 3), "a").rows[0].from, "42");
});

test("变化：AI 提出的单独一组，不当成已经发生；看全部时不列开场", () => {
  const list = [change(1, "a", 0, "42"), change(2, "a", 5, "60"), change(3, "a", 8, "99", { pending: true }), change(4, "a", 9, "", { ended: true })];
  const { rows, proposed } = changeRows(list, "", "已经结束");
  assert.deepEqual(proposed.map((r) => [r.from, r.to]), [["60", "99"]]);
  assert.deepEqual(rows.map((r) => [r.from, r.to]), [["60", "已经结束"], ["42", "60"]]);
});

test("选章：先列最近的；打数字按章号，正好那一章排最前；打字按章名", () => {
  const all = Array.from({ length: 30 }, (_, i) => ({ id: i + 1, number: i + 1, name: i === 4 ? "过潮节" : "" }));
  assert.deepEqual(findChapters(all, "").map((c) => c.number), [30, 29, 28, 27, 26, 25, 24]);
  assert.equal(findChapters(all, "2")[0].number, 2);
  assert.deepEqual(findChapters(all, "过潮").map((c) => c.number), [5]);
  assert.deepEqual(findChapters(all, "99"), []);
});

const system = () => normal().world.systems[0];

test("力量体系：共用层跟着上一层选中的走，每个上一层的项各列一次", () => {
  const s = system();
  assert.equal(columnOf(s, ["a"], 2), null); // 第二层还没选中，第三层不出现
  assert.deepEqual(columnOf(s, ["a", "a1"], 2).map((x) => x.id), ["h1", "h2", "h3"]);
  assert.equal(itemAt(s, ["a", "a3", "h2"]).name, "烧得稳");
  assert.equal(placesIn(s).filter((p) => p.item.id === "h2").length, 5);
});

test("力量体系：加、改、删都不动原来那份；删一项会清掉指着它的「前身」", () => {
  const s = system();
  const before = JSON.stringify(s);
  const added = addItem(s, ["a"], 1, { id: null, name: "六级" });
  assert.equal(columnOf(added, ["a"], 1).length, 6);
  assert.equal(itemAt(changeItem(s, ["a", "a2"], { name: "改过" }), ["a", "a2"]).name, "改过");
  const removed = removeItem(s, ["a", "a2"]);
  assert.equal(itemAt(removed, ["a", "a2"]), null);
  assert.equal(itemAt(removed, ["a", "a3"]).before, null);
  assert.equal(JSON.stringify(s), before);
});

test("力量体系：共用改回各写各的，内容抄给每一项，不丢；再设为共用用眼前那一列", () => {
  const split = toggleShared(system(), ["a", "a1"], 2);
  assert.equal(split.layers[2].shared, false);
  for (const id of ["a1", "a5"]) assert.deepEqual(columnOf(split, ["a", id], 2).map((x) => x.id), ["h1", "h2", "h3"]);
  const only = removeItem(split, ["a", "a1", "h3"]);
  assert.deepEqual(columnOf(toggleShared(only, ["a", "a1"], 2), ["a", "a5"], 2).map((x) => x.id), ["h1", "h2"]);
});

test("力量体系：删一层，它右边的一起没，左边的不动", () => {
  const cut = removeLayer(addLayer(system(), "第四层", false), 1);
  assert.deepEqual(cut.layers.map((l) => l.name), ["路子"]);
  assert.deepEqual(cut.items.map((x) => x.items), [[], [], []]);
});

test("按引用找：改了名用现在的名字，删了的标出来、留着当时的名字", () => {
  const { world } = normal();
  world.entries.find((e) => e.id === 12).name = "北渡口";
  world.entries = world.entries.filter((e) => e.id !== 24);
  const book = indexWorld(world);
  assert.equal(book.resolve("entry:12", "南渡口").name, "北渡口");
  assert.deepEqual([book.resolve("entry:24", "灯油").gone, book.resolve("entry:24", "灯油").name], [true, "灯油"]);
  assert.equal(book.resolve("system:1/a/a3/h2").name, "烧得稳");
  assert.equal(book.resolve("person:9").head, "未分配");
});

test("归属：派系没了的人回到未分配；其他归属的人在两边都列", () => {
  const { world } = normal();
  world.entries = world.entries.filter((e) => e.id !== 14);
  const book = indexWorld(world);
  assert.deepEqual(book.membersOf("").own.map((p) => p.name).sort(), ["盐婆", "许三"].sort());
  assert.deepEqual(book.membersOf(15).guest.map((p) => p.name), ["贺川"]);
  assert.deepEqual(book.membersOf(12).own.map((p) => p.tier).slice(0, 2), ["lead", "main"]);
});

test("在谁手里：用完的不算", () => {
  const book = indexWorld(normal().world);
  assert.deepEqual(book.holdersOf(24).map((h) => h.person.name), ["沈渡"]);
  assert.deepEqual(book.holdersOf(27), []);
});

test("能力牌：有前身的一层给级数，带数字的给进度条，指的东西没了不报错", () => {
  const book = indexWorld(normal().world);
  const [lamp, , breath] = book.personOf(1).items;
  assert.deepEqual(tileOf(book, lamp, PERSON).ladder, { size: 5, at: 2 });
  assert.equal(tileOf(book, breath, PERSON).bar, 55);
  assert.equal(tileOf(book, { ...lamp, ref: "system:1/a/没有" }, PERSON).gone, true);
  assert.equal(tileOf(book, { ...lamp, ref: "system:99/x" }, PERSON).gone, true);
});

test("能看变化的东西：没有数量的资源变的是状态；归属只能看", () => {
  const tracks = tracksOf(indexWorld(normal().world), "person:1");
  const kind = (key) => tracks.find((t) => t.key === key).kind;
  assert.deepEqual(["item:6", "item:7", "item:4", "relation:1", "text:identity", "affiliation"].map(kind), ["number", "status", "state", "relation", "text", "affiliation"]);
});

test("换密度：5 条正常，6 条中卡，13 条小签；正在新建时按中卡", () => {
  assert.deepEqual([densityOf(5), densityOf(6), densityOf(12), densityOf(13), densityOf(2, true)], ["", "md", "md", "sm", "md"]);
  const person = normal().world.people[0];
  assert.equal(hasManyThings(person), false);
  assert.equal(hasManyThings({ ...person, other_affiliations: [1, 2, 3, 4] }), true);
});

test("挑引用：资源只列物品，已经挑过的不再列", () => {
  const book = indexWorld(normal().world);
  assert.deepEqual(pickGroups(book, "resource", ["entry:24"]).flatMap((g) => g.options.map((o) => o.name)), ["黄铜哨", "旧航图", "桐油"]);
  assert.ok(pickGroups(book, "text").some((g) => g.people));
});

test("没选到底时一路接着列第一项；空的那一层停住", () => {
  const s = system();
  assert.deepEqual(opened(s, []).slice(0, 1), [s.items[0].id]);
  assert.deepEqual(opened(s, ["a", "a5"]).slice(0, 2), ["a", "a5"]);
  assert.deepEqual(opened({ layers: [{ name: "一" }], items: [] }, []), []);
});

test("新建：缺什么写什么；重名只提醒，同一列里重名才拦", () => {
  const book = indexWorld(normal().world);
  const entry = newForm("entry", { book, kind: book.kindOf(8) });
  assert.equal(draftProblem(entry.fields, entry.start), "缺少「名字」「一句话」");
  assert.equal(draftProblem(entry.fields, { ...entry.start, name: "灯油", one: "一句" }), "");
  const item = newForm("item", { system: system(), path: ["a"], depth: 1 });
  assert.notEqual(draftProblem(item.fields, { ...item.start, name: "一级 提灯" }), "");
  assert.notEqual(draftProblem(item.fields, { ...item.start, name: "新的", from: "1" }), "");
  assert.equal(draftProblem(item.fields, { ...item.start, name: "新的", from: "1", to: "5" }), "");
});

test("没写档位的人排在最后，不当成主角", () => {
  assert.equal(tierRank("lead"), 0);
  assert.ok(tierRank("") > tierRank("tool"));
});
