import { computed, onBeforeUnmount, shallowRef, watch } from "vue";
import { ROUTE_REVIEW } from "../labels/stageRoute.js";
import { doingOf } from "../review/model.js";
import { beatOf, fixKey, openPlay } from "./reviewPlay.js";

const OLD = "old"; // 升级以前写的、一直没审的几章，也单占一项：不是审过一次
const still = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * 审核在路线图上的样子。reviews() 是审过的每一次（还没读到是 null），tips() 是等他定的改图提议（待处理里 kind 是 tip 的）。
 *   playing  动画正放着的那一次 { id, chapterIds, whole 整段一起亮, at 正亮着哪一章 }，没在放是 null
 *   bar      顶上那一条 { round, say, jobId 能停的那件活, lit 亮着的几章 }，没在审是 null
 *   flags    章 id → { fixed AI 改过几处, waiting 几件等他定, fresh 这一拍刚落下的 }
 *   seals    阶段 id → 最近审过的那一次
 *   tips     要画的几条提议，见 tipLayout.js
 *   skip()   直接看结果
 */
export function useRouteReview(reviews, tips) {
  const now = shallowRef(null);
  const play = openPlay({ changed: (next) => (now.value = next), still });
  const list = computed(() => (reviews() || []).filter((r) => r.why !== OLD));
  watch(list, (now) => reviews() && play.observe(now), { immediate: true });
  onBeforeUnmount(play.stop);

  const live = computed(() => list.value.find((r) => r.state === "running") || null);
  const shown = computed(() => (now.value && list.value.find((r) => r.id === now.value.id)) || live.value); // 顶上说的是哪一次
  const beat = computed(() => now.value?.beat || (live.value && beatOf(live.value)));
  // 审着时重写了、这次没看的几章不亮
  const idsOf = ({ chapters, skipped = [] }) => chapters.map((c) => c.id).filter((id) => !skipped.some((x) => x.chapter_id === id));
  const playing = computed(() => now.value && shown.value && { id: now.value.id, chapterIds: idsOf(shown.value), whole: now.value.beat.whole, at: now.value.beat.at });

  function sayOf(review, { step, at, why, fixes }) {
    const no = review.chapters.find((c) => c.id === at)?.no;
    return no && fixes.length ? ROUTE_REVIEW.landed(no, why) : doingOf({ step, at, chapters: review.chapters });
  }
  const bar = computed(() => {
    const review = shown.value;
    if (!review) return null;
    const on = beat.value;
    return {
      round: on?.round || Math.max(1, review.round),
      say: on ? sayOf(review, on) : doingOf(review),
      jobId: review.state === "running" ? review.job_id : "",
      lit: !on ? [] : on.whole ? idsOf(review) : [on.at],
    };
  });

  // 动画还没放到的先不摆出来：改动等它那一拍，要他定的等头一遍通读完
  const queued = computed(() => new Set(now.value?.queue.flatMap((b) => b.fixes)));
  const veiled = computed(() => (now.value?.beat.whole && now.value.beat.round === 1 ? now.value.id : ""));
  const flags = computed(() => {
    const made = new Map();
    const at = (id) => made.get(id) || made.set(id, { fixed: 0, waiting: 0, fresh: false }).get(id);
    for (const review of list.value) {
      for (const f of review.fixes) {
        if (f.state !== "now" || queued.value.has(fixKey(f))) continue;
        at(f.chapter_id).fixed++;
        if (now.value?.beat.fixes.includes(fixKey(f))) at(f.chapter_id).fresh = true;
      }
      if (review.id !== veiled.value) for (const x of review.opinions) if (x.state === "open") at(x.chapter_id).waiting++;
    }
    return made;
  });
  const seals = computed(() => new Map(list.value.filter((r) => r.state === "done" && r.stage_id && r.id !== now.value?.id).map((r) => [r.stage_id, r.id])));
  const drawn = computed(() => tips().filter((x) => x.review !== veiled.value).map(({ id, idea }) => ({ id, op: idea.op, what: idea.what, chapterIds: idea.chapters.map((c) => c.chapter_id) })));
  return { playing, bar, flags, seals, tips: drawn, skip: play.skip };
}
