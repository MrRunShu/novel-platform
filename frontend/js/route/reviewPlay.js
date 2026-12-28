// 审核的动画放到哪了。后台改得比动画快，中间的几章一次就全来了：排成一拍一拍，挨个放过去，自己追上。
// 前半是纯函数（两次读到的样子之间差哪几拍），node 里能直接测；后半管计时。
import { MOST_ROUNDS } from "../review/model.js";

const RUNNING = "running";
export const fixKey = (f) => `${f.chapter_id}/${f.round}/${f.index}`;

/**
 * 一拍：{ whole 整段一起亮，不是就只亮 at 那一章, step, at, round, fixes 这一拍落下的改动, why }
 * 看过的样子（cursor）：{ state, round, fixes 见过的改动, light 最后亮着的那一拍 }。light 和 fixes 有了，下一次只补没见过的。
 */
const wholeBeat = (round) => ({ whole: true, step: "checking", at: "", round, fixes: [], why: "" });
const oneBeat = (step, at, round, fixes = []) => ({ whole: false, step, at, round, fixes: fixes.map(fixKey), why: fixes[0]?.why || "" });

// 现在亮着的该是哪一拍。通读一次读完整段，没有「查到第几章」；刚说要改、还没说改哪一章时没有
export function beatOf({ step, at, round }, reached = 0) {
  if (step === "checking" || !step) return wholeBeat(Math.max(reached, Math.min(round + 1, MOST_ROUNDS)));
  return at ? oneBeat(step, at, Math.max(reached, round, 1)) : null;
}

export function cursorOf(review) {
  const light = review.state === RUNNING ? beatOf(review) : null;
  return { state: review.state, round: Math.max(light?.round || 0, review.round), fixes: new Set(review.fixes.map(fixKey)), light };
}

/** was 是上一次看到的样子，没见过就从头放。→ { beats, cursor } */
export function beatsSince(was, review) {
  const beats = [];
  let light = was?.light || null;
  let round = was?.round || 0;
  const push = (beat) => {
    beats.push(beat);
    light = beat;
    round = beat.round;
  };
  if (!was) push(wholeBeat(1));
  const seen = was?.fixes || new Set();
  const groups = new Map();
  for (const f of review.fixes) {
    if (seen.has(fixKey(f))) continue;
    const key = `${f.round}/${f.chapter_id}`;
    groups.set(key, [...(groups.get(key) || []), f]);
  }
  for (const own of [...groups.values()].sort(([a], [b]) => a.round - b.round || a.no - b.no)) {
    const [first] = own;
    if (first.round > round) push(wholeBeat(first.round)); // 改完一轮又通读了一遍，那一下太快没看到
    push(oneBeat("revising", first.chapter_id, first.round, own));
  }
  if (review.state === RUNNING) {
    const now = beatOf(review, round);
    const same = light && now && light.whole === now.whole && light.at === now.at && light.step === now.step && light.round === now.round;
    if (now && !same) push(now);
  } else {
    light = null;
  }
  return { beats, cursor: { state: review.state, round, fixes: new Set([...seen, ...review.fixes.map(fixKey)]), light } };
}

const TIME = { whole: 1500, landed: 900, plain: 450 }; // 一拍至少亮多久
const HURRY_FROM = 4; // 后面排着的比这多，就放快
const HURRY_MOST = 0.28;
export const dwellOf = (beat, behind) => TIME[beat.whole ? "whole" : beat.fixes.length ? "landed" : "plain"] * (beat.whole ? 1 : Math.max(HURRY_MOST, Math.min(1, HURRY_FROM / Math.max(1, behind))));

/**
 * 看着这张卡审过的每一次，正在审的那一次一拍一拍放。头一次读到的都当成看过了：刷新、换页回来从现在的地方接，不从头播。
 *   observe(list)  读到新的一份就给它；还没读到是 null，不用给
 *   skip()         直接看结果：这一次不再放
 *   stop()         页面没了
 *   changed({ id, beat, queue }｜null)  正放着哪一次、哪一拍、后面还排着哪几拍；没在放是 null
 * still() 为真（系统设了减少动态效果）时什么都不放。
 */
export function openPlay({ changed, still, later = setTimeout, cancel = clearTimeout }) {
  let list = [];
  let seen = null; // 审核 id → 看过的样子
  let now = null;
  let ready = false; // 这一拍亮够久了
  let timer = 0;

  function show(beat, queue) {
    now = { ...now, beat, queue };
    ready = false;
    changed(now);
    cancel(timer);
    timer = later(() => {
      ready = true;
      next();
    }, dwellOf(beat, queue.length));
  }
  function next() {
    if (!now || !ready) return;
    const [beat, ...queue] = now.queue;
    if (beat) return show(beat, queue);
    if (seen.get(now.id).state !== RUNNING) finish();
  }
  function finish() {
    cancel(timer);
    now = null;
    changed(null);
    look(); // 放着的时候又审起了别的一次
  }
  function begin(id, beats) {
    now = { id, beat: null, queue: [] };
    show(beats[0], beats.slice(1));
  }
  function look() {
    if (now && !list.some((r) => r.id === now.id)) return finish(); // 审的几章都撤没了，这一次整个没了
    for (const review of list) {
      if (now && now.id !== review.id) continue;
      const was = seen.get(review.id);
      const { beats, cursor } = beatsSince(was, review);
      seen.set(review.id, { ...cursor, quiet: was?.quiet });
      if (now) {
        if (![RUNNING, "done"].includes(review.state)) return finish(); // 停了、断了：不接着放
        if (beats.length) {
          now = { ...now, queue: [...now.queue, ...beats] };
          changed(now);
        }
        next();
      } else if (!still() && !was?.quiet && beats.length && (review.state === RUNNING || (review.state === "done" && (!was || was.state === RUNNING)))) {
        begin(review.id, beats);
      }
    }
  }
  function observe(reviews) {
    list = reviews;
    if (seen) return look();
    seen = new Map(reviews.map((r) => [r.id, cursorOf(r)]));
    const live = reviews.find((r) => r.state === RUNNING);
    if (live && !still()) begin(live.id, [seen.get(live.id).light || wholeBeat(Math.max(1, live.round))]);
  }
  function skip() {
    if (!now) return;
    seen.get(now.id).quiet = true;
    finish();
  }
  return { observe, skip, stop: () => cancel(timer) };
}
