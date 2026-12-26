import { BLUEPRINT, NAV } from "./labels.js";

const TONES = 4; // 来源有几种颜色，见 templates.css

// 蓝本的十格：九类加力量体系，各自来自哪份模板。纯函数，融合页和主模板卡都照它画。
// parts：[{ part, name, items, from: { id, name } }]，from.id 空 = AI 合写的；sources：用到的几份，主模板在最前，各带了哪几类
export function mixingOf(book) {
  const { blueprint, kinds, systems } = book.world;
  const main = blueprint.chosen || { id: blueprint.main, name: blueprint.name }; // 选好了还没写进书的，也能先挑
  const cell = (part, name, items) => {
    const from = blueprint.mix[part] || main;
    return { part, name, items, from: { id: from.id, name: from.name || BLUEPRINT.byAi } };
  };
  const parts = kinds.filter((k) => k.builtin).flatMap((k) => {
    const items = book.entriesOf(k.id);
    return k.builtin === "rules" ? [cell("rules", NAV.rules, items), cell("systems", NAV.systems, systems)] : [cell(k.builtin, k.name, items)];
  });
  const ids = [...new Set([main.id, ...parts.map((p) => p.from.id)])];
  const templates = ids.filter(Boolean);
  // 还没用到的模板也要一个颜色（挑的时候列着）
  const toneOf = (id) => (!id ? "wt-tone-ai" : templates.includes(id) ? "wt-tone" + (templates.indexOf(id) % TONES) : "wt-tone-other");
  const sources = ids.map((id) => {
    const mine = parts.filter((p) => p.from.id === id);
    return { id, tone: toneOf(id), text: id === main.id ? main.name + BLUEPRINT.isMain : BLUEPRINT.source(mine[0].from.name, mine.map((p) => p.name)) };
  });
  return { parts, sources, toneOf };
}
