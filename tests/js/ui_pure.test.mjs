// 界面底座里不碰页面的几个纯函数：线色、设置数据里选模型。node --test 直接跑。
import assert from "node:assert/strict";
import { test } from "node:test";
import { menuModels, compactPercent, effortOf, modelKey, ownModel, parseKey, searchModels, shortTokens, usedPercent } from "../../frontend/js/settings/modelOptions.js";
import { bookCover, bookInitial } from "../../frontend/js/shell/bookCover.js";
import { LINE_COLORS, NO_LINE_INK, lineInk, nextLineColor } from "../../frontend/js/ui/linePalette.js";

// 相对亮度和对比度（WCAG）
const luminance = (hex) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((c) => (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
};
const contrast = (a, b) => (Math.max(luminance(a), luminance(b)) + 0.05) / (Math.min(luminance(a), luminance(b)) + 0.05);

test("线色当字色用的那一档，在卡片底上对比度够 4.5", () => {
  for (const c of LINE_COLORS) assert.ok(contrast(c.ink, "#FDFCF9") >= 4.5, `${c.name} ${c.ink} 只有 ${contrast(c.ink, "#FDFCF9").toFixed(2)}`);
});

test("自动配色：不给雾蓝和姜黄；先挑没用过的，都用过了挑用得最少的", () => {
  const auto = LINE_COLORS.filter((c) => c.auto).map((c) => c.color);
  assert.equal(auto.length, 10);
  assert.ok(!auto.includes("#5F7F9E") && !auto.includes("#9A7B1F"));
  assert.equal(nextLineColor([]), auto[0]);
  assert.equal(nextLineColor([auto[0], auto[1].toLowerCase()]), auto[2]);
  const twice = [...auto, ...auto.filter((c) => c !== auto[4])];
  assert.equal(nextLineColor(twice), auto[4]);
});

test("线的字色：表里的用深一档，没有线用灰，旧数据里表外的颜色原样用", () => {
  assert.equal(lineInk("#b5935a"), "#806431");
  assert.equal(lineInk(""), NO_LINE_INK);
  assert.equal(lineInk("#123456"), "#123456");
});

test("书脊：没起名的书用灰的、上面不写字；同一本书每次同一种颜色", () => {
  assert.equal(bookCover({ id: "x", name: "" }), "#E9E7E0");
  assert.equal(bookInitial({ id: "x", name: "" }), "");
  assert.equal(bookInitial({ id: "x", name: "为美好的世界" }), "为");
  assert.equal(bookCover({ id: "abc", name: "书" }), bookCover({ id: "abc", name: "书改名了" }));
  assert.equal(bookCover({ id: "x", name: "书", cover: "#111111" }), "#111111");
});

const provider = (id, over) => ({ id, label: id.toUpperCase(), connected: true, missing_package: "", models: [], ...over });
const settings = {
  providers: [
    provider("a", { models: [{ name: "a/one" }, { name: "a:two" }] }),
    provider("b", { connected: false, models: [{ name: "b1" }] }),
    provider("c", { missing_package: "some-package", models: [{ name: "c1" }] }),
    provider("d", { models: [{ name: "d1" }] }),
  ],
  tasks: { chat: { using: { recommended_percent: 80 } } },
  compact_at: null,
};

test("能选的模型：只有连上了、包也装了的服务商的", () => {
  assert.deepEqual(menuModels(settings, "").map((m) => [m.provider, m.model, m.providerLabel]), [["a", "a/one", "A"], ["a", "a:two", "A"], ["d", "d1", "D"]]);
});

test("下拉每家最多 12 个：正在用的、收藏的、手动加的、内置的先占，先后不变；不提供了的只在正选着它时列", () => {
  const listed = Array.from({ length: 300 }, (_, i) => ({ name: "m" + i }));
  listed[250].in_use = true;
  listed[200].own = true;
  const models = [{ name: "in", built_in: true }, { name: "old", built_in: true, gone: true }, ...listed];
  const many = { providers: [provider("a", { favorites: ["m299"], models })] };
  const names = (current) => menuModels(many, current).map((m) => m.model);
  assert.deepEqual(names(""), ["m299", "in", "m0", "m1", "m2", "m3", "m4", "m5", "m6", "m7", "m200", "m250"]);
  assert.ok(names(modelKey("a", "old")).includes("old"));
  assert.equal(names(modelKey("a", "old")).length, 12);
});

test("思考强度那一格：写实际用的那一档；认不出的服务商、模型没有的那一档都不算单独设过", () => {
  const using = { effort: "low", efforts: ["low", "high"] };
  const at = (chosen, now = using) => effortOf({ ...settings, default: { chosen: {}, using }, tasks: { chat: { chosen: { provider: "", model: "", effort: "", ...chosen }, using: now } } }, "chat");
  const short = ({ text, value, own, follows, options }) => [text, value, own, follows, options[0]?.label];
  assert.deepEqual(short(at({})), ["低", "", false, true, "跟随默认"]);
  assert.deepEqual(short(at({ effort: "medium" })), ["低", "", false, true, "跟随默认"]);
  assert.deepEqual(short(at({ effort: "low" })), ["低", "low", true, true, "跟随默认"]);
  assert.deepEqual(short(at({ provider: "a", model: "a/one" }, { ...using, effort: "" })), ["自动", "", false, false, "自动"]);
  assert.deepEqual(short(at({ provider: "以后才有的", model: "m" })), ["低", "", false, true, "跟随默认"]);
  assert.deepEqual(short(at({ provider: "a", model: "a/one" }, { effort: "", efforts: [] })), ["不支持", "", false, false, undefined]);
  assert.equal(at({ provider: "a", model: "a/one" }, { effort: "", efforts: null }).text, "—"); // 还没查过，不能说「不支持」
  assert.deepEqual(short(at({}, { effort: "", efforts: [] })), ["—", "", false, true, undefined]);
  assert.deepEqual(ownModel({ ...settings, tasks: { chat: { chosen: { provider: "以后才有的", model: "m" } } } }, "chat"), { provider: "", model: "" });
});

test("服务商和模型拼成一个值再拆开：模型名里有斜杠、冒号也不乱", () => {
  assert.deepEqual(parseKey(modelKey("openrouter", "google/gemini:free")), { provider: "openrouter", model: "google/gemini:free" });
  assert.equal(modelKey("", ""), "");
  assert.deepEqual(parseKey(""), { provider: "", model: "" });
});

test("搜模型：几个词都要对上，不分大小写", () => {
  const models = [{ name: "openai/GPT-4o-mini" }, { name: "openai/gpt-4o" }, { name: "google/gemini" }];
  assert.deepEqual(searchModels(models, "gpt MINI").map((m) => m.name), ["openai/GPT-4o-mini"]);
  assert.equal(searchModels(models, "  ").length, 3);
  assert.equal(searchModels(models, "claude").length, 0);
});

test("用量：知道上限给百分比，不知道给 null；数字缩写", () => {
  assert.equal(usedPercent(650000, 1048576), 62);
  assert.equal(usedPercent(5, 0), null);
  assert.equal(usedPercent(5, null), null);
  assert.equal(usedPercent(9e9, 1000), 100);
  assert.deepEqual([shortTokens(79000), shortTokens(1048576), shortTokens(512)], ["79K", "1M", "512"]);
});

test("自动压缩在哪一档：选了用选的，没选用推荐的，关了就是关了", () => {
  assert.equal(compactPercent(settings), 80);
  assert.equal(compactPercent({ ...settings, compact_at: 60 }), 60);
  assert.equal(compactPercent({ ...settings, compact_at: "off" }), "off");
  assert.equal(compactPercent({ ...settings, tasks: { chat: { using: null } } }), null);
});

test("思考强度照官方的档位列，没选时写官方默认的那一档；不知道默认的才写自动", () => {
  const using = (provider, efforts, default_effort, effort = "") => ({ provider, model: "m", efforts, default_effort, effort });
  const none = { provider: "", model: "", effort: "" };
  const own = (provider) => ({ provider, model: "m", effort: "" });
  const deepseek = using("deepseek", ["none", "low", "high", "max"], "none");
  const settings = {
    providers: ["deepseek", "google", "claude"].map((id) => ({ id })),
    default: { chosen: own("deepseek"), using: deepseek },
    tasks: {
      chat: { chosen: none, using: deepseek },
      review: { chosen: own("google"), using: using("google", ["minimal", "low", "medium", "high"], "medium") },
      writing: { chosen: own("claude"), using: using("claude", ["low", "high"], "") },
    },
  };
  const shown = (task) => {
    const { text, value, options } = effortOf(settings, task);
    return [text, value, options.map((o) => o.label)];
  };
  assert.deepEqual(shown(), ["不思考", "none", ["不思考", "低", "高", "最高"]]);
  assert.deepEqual(shown("chat"), ["不思考", "", ["跟随默认", "不思考", "低", "高", "最高"]]);
  assert.deepEqual(shown("review"), ["中", "medium", ["极低", "低", "中", "高"]]);
  assert.deepEqual(shown("writing"), ["自动", "", ["自动", "低", "高"]]);
});
