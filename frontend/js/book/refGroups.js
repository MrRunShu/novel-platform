// 阶段卡「引用内容」能挑的：书里已有的伏笔、人物、势力、写过的事。纯函数。
import { COMMON, REFS } from "../labels/base.js";

const HERO = "lead"; // 主角每一段都在，不用点名

/**
 * lines、world、toc 是后端的整份，route 是这张卡的路线图；有一份还没读出来就返回 null。
 * 写过的事：这张卡是路线图上写完了的一件件，别的卡没有逐件的清单，列写完的章。近的在前。
 * → [{ name, items: [{ ref, name, note }] }]，见 ui/RefPicker.js
 */
export function refGroups({ lines, world, toc, route }) {
  if (!lines || !world || !toc || !route) return null;
  const factions = world.kinds.find((k) => k.builtin === "factions")?.id;
  const chapterOf = new Map(route.chapters.filter((c) => c.status === "done").flatMap((c) => c.step_ids.map((id) => [id, c])));
  const steps = route.steps.filter((s) => chapterOf.has(s.id) && s.event);
  const here = new Set(route.chapters.map((c) => c.id));
  const chapters = toc.flatMap((x) => (x.type === "volume" ? x.cards : [x])).flatMap((card) => card.chapters).filter((c) => !here.has(c.id));
  const groups = [
    [REFS.seeds, lines.seeds.filter((s) => !s.closed).map((s) => ({ ref: `seed:${s.id}`, name: s.text, note: s.planted ? COMMON.chapter(s.planted.no) : "" }))],
    [REFS.people, world.people.filter((p) => !p.pending && p.tier !== HERO).map((p) => ({ ref: `person:${p.id}`, name: p.name, note: REFS.tiers[p.tier] || "" }))],
    [REFS.factions, world.entries.filter((e) => e.kind_id === factions && !e.pending).map((e) => ({ ref: `entry:${e.id}`, name: e.name, note: "" }))],
    [
      REFS.told,
      [
        ...steps.map((s) => ({ ref: `step:${s.id}`, name: s.event, note: COMMON.chapter(chapterOf.get(s.id).no) })),
        ...chapters.map((c) => ({ ref: `chapter:${c.id}`, name: c.title || COMMON.chapter(c.no), note: COMMON.chapter(c.no) })),
      ].reverse(),
    ],
  ];
  return groups.map(([name, items]) => ({ name, items }));
}
