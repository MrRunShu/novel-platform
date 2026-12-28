// 打「/」认名字、挑一个放进去；每次回话用了哪几个；清单怎么筛、怎么认同名。
import assert from "node:assert/strict";
import test from "node:test";
import { skillsUsed, toRow } from "../../frontend/js/book/chatRows.js";
import { chosenIn, matching, put, slashAt, split } from "../../frontend/js/chatpanel/skillWords.js";
import { choices, listed, named } from "../../frontend/js/skills/model.js";

const S = ["听雪", "听雪剑法", "Show Not Tell"].map((name, i) => ({ id: `k${i}`, name, when: `第${i}种时候` }));
const NAMES = S.map((x) => x.name);
const lit = (text) => split(text, NAMES).filter((x) => x.name).map((x) => x.name);

test("标亮「/名字」：句首、空格、标点后都算；改坏一个字、连着别的字就不算", () => {
  assert.deepEqual(lit("/听雪 写下一章"), ["听雪"]);
  assert.deepEqual(lit("写下一章，/听雪，慢一点"), ["听雪"]);
  assert.deepEqual(lit("（/听雪）"), ["听雪"]);
  assert.deepEqual(lit("/听 写"), []);
  assert.deepEqual(lit("/听雪吧"), []);
  assert.deepEqual(lit("听雪"), []);
  assert.deepEqual(lit("写1/听雪"), []);
});

test("一句里好几个；名字互相包含时取长的；拼起来还是原来那句", () => {
  const text = "/听雪剑法 /听雪 用 /Show Not Tell。";
  assert.deepEqual(lit(text), ["听雪剑法", "听雪", "Show Not Tell"]);
  assert.equal(split(text, NAMES).map((x) => x.text).join(""), text);
  assert.deepEqual(chosenIn("/听雪 /听雪 /听雪剑法", S), [{ id: "k0", name: "听雪" }, { id: "k1", name: "听雪剑法" }]);
  assert.deepEqual(chosenIn("没有", S), []);
  assert.deepEqual(split("", NAMES), []);
});

test("正打到哪：光标前面那个「/」；网址、分数里的不算；打全了就不再弹，后面还有更长的名字才接着弹", () => {
  const at = (text) => slashAt(text, text.length, NAMES);
  assert.deepEqual(at("/"), { from: 0, word: "", loose: false });
  assert.deepEqual(at("写 /听"), { from: 2, word: "听", loose: false });
  assert.deepEqual(at("写\n/听"), { from: 2, word: "听", loose: false });
  assert.equal(at("https:/"), null);
  assert.equal(at("https://"), null);
  assert.equal(at("/听雪剑法"), null);
  assert.deepEqual(at("/听雪"), { from: 0, word: "听雪", loose: false });
  assert.equal(at("/听雪 写"), null);
  assert.deepEqual(at("/Show N"), { from: 0, word: "Show N", loose: false });
  assert.deepEqual(slashAt("/听雪", 1, NAMES), { from: 0, word: "", loose: false });
});

test("筛：名字开头对得上的在前，「什么时候用」里有的也算", () => {
  assert.deepEqual(matching(S, { word: "" }).map((x) => x.id), ["k0", "k1", "k2"]);
  assert.deepEqual(matching(S, { word: "剑" }).map((x) => x.id), ["k1"]);
  assert.deepEqual(matching(S, { word: "show" }).map((x) => x.id), ["k2"]);
  assert.deepEqual(matching(S, { word: "第2" }).map((x) => x.id), ["k2"]);
});

test("汉字后面紧跟着的「/」也弹、也标亮；日期、网址、他/她不拦", () => {
  const at = (text) => slashAt(text, text.length, NAMES);
  assert.deepEqual(at("这章用/"), { from: 3, word: "", loose: true });
  assert.deepEqual(lit("这章用/听雪 写慢点"), ["听雪"]);
  assert.deepEqual(matching(S, at("他/她")), []);
  assert.deepEqual(matching([{ name: "听雪", when: "写她" }], at("他/她")), []); // 只有「什么时候用」对得上的不算
  for (const text of ["2026/12/", "1/", "https://a.com/", "D:/"]) assert.equal(at(text), null, text);
});

test("「／」当「/」；句首、空格后面的「、」也弹，别的顿号不拦", () => {
  const at = (text) => slashAt(text, text.length, NAMES);
  assert.deepEqual(at("／听"), { from: 0, word: "听", loose: false });
  assert.deepEqual(lit("／听雪 写"), ["听雪"]);
  assert.deepEqual(at("、"), { from: 0, word: "", loose: true });
  assert.deepEqual(at("写 、听"), { from: 2, word: "听", loose: true });
  assert.equal(at("刀、"), null);
  assert.equal(put("写 、听", at("写 、听"), 4, "听雪").text, "/听雪 ");
});

test("名字一字不差的排第一", () => {
  const skills = [{ name: "打斗节奏", when: "" }, { name: "打斗", when: "" }];
  assert.deepEqual(matching(skills, { word: "打斗" }).map((x) => x.name), ["打斗", "打斗节奏"]);
});

test("挑中一个：换掉打到一半的字，后面留一个空格，不多不少", () => {
  const pick = (text, caret, name) => {
    const { from, to, text: word } = put(text, slashAt(text, caret, NAMES), caret, name);
    return text.slice(0, from) + word + text.slice(to);
  };
  assert.equal(pick("/听", 2, "听雪"), "/听雪 ");
  assert.equal(pick("写 /听 慢一点", 4, "听雪"), "写 /听雪 慢一点");
  assert.equal(pick("/听剑法 写", 2, "听雪剑法"), "/听雪剑法 写"); // 名字打坏了，光标停在中间
  assert.equal(pick("/听，写", 2, "听雪"), "/听雪 ，写");
});

test("用了哪几个写在这一次最后一句回话下面；用不了的不算；没说完先不写", () => {
  const author = (id, ...names) => ({ id, kind: "author", skills: names.map((name) => ({ id: name, name })) });
  const rows = [
    author("a", "听雪"), { id: "b", kind: "ai" }, { id: "c", kind: "skills", names: ["观火", "听雪"] }, { id: "d", kind: "ai" }, { id: "e", kind: "done" },
    author("f", "听雪"), { id: "g", kind: "hint", off: ["听雪"] }, { id: "h", kind: "ai" },
    author("i", "听雪"), { id: "j", kind: "done" },
  ];
  assert.deepEqual([...skillsUsed(rows, false)], [["d", ["听雪", "观火"]], ["j", ["听雪"]]]);
  const later = [author("a", "听雪"), { id: "b", kind: "ai" }, { id: "c", kind: "hint", off: ["听雪"] }];
  assert.deepEqual([...skillsUsed(later, false)], [["b", ["听雪"]]]); // 后来才停用的，不改口
  assert.deepEqual([...skillsUsed(rows, true)], [["d", ["听雪", "观火"]]]);
});

test("后端记下的那一句带着指定的几个", () => {
  const skills = [{ id: "k0", name: "听雪" }];
  assert.deepEqual(toRow({ role: "user", text: "/听雪 写", uuid: "u", chosen_skills: skills }).skills, skills);
  assert.deepEqual(toRow({ role: "user", text: "写", uuid: "u" }).skills, []);
  assert.match(toRow({ role: "event", event: "skill_off", data: { names: ["听雪"], why: "停用了" } }).text, /「听雪」停用了，这次没有用上/);
});

test("清单：按分类、按字筛；同名不分大小写和空格；能选的分类自带的在前、未分类最后", () => {
  const skills = [{ name: "Show  not", when: "对话", category: "通用" }, { name: "听雪", when: "打斗", category: "未分类" }];
  assert.equal(listed(skills, { category: "通用", word: "" }).length, 1);
  assert.equal(listed(skills, { category: "", word: "打斗" })[0].name, "听雪");
  assert.equal(named(skills, " show NOT "), skills[0]);
  assert.deepEqual(choices({ builtin_categories: ["通用", "玄幻"], categories: ["通用", "我的", "未分类"] }), ["通用", "玄幻", "我的", "未分类"]);
});
