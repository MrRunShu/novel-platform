import assert from "node:assert/strict";
import { test } from "node:test";
import { bandsOf } from "../../frontend/js/worldtemplates/blend.js";
import { search, shelve, sizeOf } from "../../frontend/js/worldtemplates/library.js";

const t = (id, groups, more = {}) => ({ id, name: id, one: "", groups, aliases: [], about: {}, ...more });
const groups = [{ id: "a", name: "水上" }, { id: "empty", name: "空的" }, { id: "b", name: "行路" }];
const ids = (list) => list.map((x) => x.id);

test("没有模板的大类不要，一份能在几个大类里", () => {
  const { groups: shelves } = shelve({ groups, templates: [t("two", ["b"]), t("one", ["a", "b"])] });
  assert.deepEqual(ids(shelves), ["a", "b"]);
  assert.deepEqual(shelves.map((g) => ids(g.items)), [["one"], ["two", "one"]]);
});

test("放在几个大类里的只算一份，大类的先后按名单", () => {
  const { all } = shelve({ groups, templates: [t("one", ["b", "a"]), t("two", ["b"]), t("three", ["a"])] });
  assert.deepEqual(ids(all), ["one", "three", "two"]);
  assert.deepEqual(all[0].groups.map((g) => g.name), ["水上", "行路"]);
});

test("搜名字、别名、大类、简介，几个词都要有；不搜「和相近的不同」", () => {
  const { all } = shelve({ groups, templates: [t("Boat", ["a"], { aliases: ["漂流"], about: { hero: "船工", differs: "和 cart 不同" } }), t("cart", ["b"])] });
  for (const q of ["boat", "漂流", "水上", "船工", " 船工  漂流 "]) assert.deepEqual(ids(search(all, q)), ["Boat"], q);
  assert.deepEqual(ids(search(all, "cart")), ["cart"]);
  assert.deepEqual(search(all, "船工 行路"), []);
});

test("力量体系单独数", () => {
  assert.deepEqual(sizeOf({ places: { n: 3 }, rules: { n: 4 }, systems: { n: 2 } }), { entries: 7, systems: 2 });
});

test("融合方案按来源分段：合写在前，主的在后，空的不要", () => {
  const part = (name, from) => ({ part: name, name, from });
  const blend = { main: { id: "m", name: "甲" }, aids: [{ id: "x", name: "乙" }, { id: "y", name: "丙" }], plan: { parts: [part("a", "main"), part("b", "y"), part("c", "both"), part("d", "main")] } };
  assert.deepEqual(bandsOf(blend).map((b) => [b.title, b.parts.map((p) => p.name)]), [["两边合写", ["c"]], ["用「丙」的", ["b"]], ["用「甲」的", ["a", "d"]]]);
  assert.equal(bandsOf({ ...blend, aids: [], plan: { parts: [part("c", "both")] } })[0].title, "按你的话改写");
});
