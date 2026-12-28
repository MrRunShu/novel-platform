// frontend/js/route/reviewPlay.js：审核的动画怎么追上后台。node --test 直接跑。
import assert from "node:assert/strict";
import { test } from "node:test";
import { beatsSince, cursorOf, dwellOf, openPlay } from "../../frontend/js/route/reviewPlay.js";

const fix = (no, round, index = 0) => ({ chapter_id: "c" + no, no, round, index, why: "错字", state: "now" });
const review = (over = {}) => ({ id: "v", state: "running", step: "checking", at: null, round: 0, chapters: [], fixes: [], ...over });
const shown = (beats) => beats.map((b) => `${b.whole ? "整段" : b.at}/${b.round}${b.fixes.length ? "+" + b.fixes.length : ""}`);

// 假的钟：run(毫秒) 往前走
function clock() {
  let now = 0;
  let queue = [];
  return {
    later: (work, wait) => (queue.push({ at: now + wait, work }), queue.at(-1)),
    cancel: (x) => (queue = queue.filter((y) => y !== x)),
    run(ms) {
      const until = now + ms;
      for (;;) {
        const next = queue.filter((x) => x.at <= until).sort((a, b) => a.at - b.at)[0];
        if (!next) break;
        now = next.at;
        queue = queue.filter((x) => x !== next);
        next.work();
      }
      now = until;
    },
  };
}
function start(still = false) {
  const time = clock();
  const seen = [];
  let now = null;
  const play = openPlay({ changed: (x) => ((now = x), seen.at(-1) !== (x ? shown([x.beat])[0] : "完") && seen.push(x ? shown([x.beat])[0] : "完")), still: () => still, later: time.later, cancel: time.cancel });
  return { play, time, seen, now: () => now };
}

test("一次没看到的几章都补上，按第几轮、第几章排；两轮中间补一次通读", () => {
  const was = cursorOf(review());
  const now = review({ step: "revising", at: "c5", round: 2, fixes: [fix(5, 1), fix(3, 1), fix(3, 1, 1), fix(4, 2)] });
  assert.deepEqual(shown(beatsSince(was, now).beats), ["c3/1+2", "c5/1+1", "整段/2", "c4/2+1", "c5/2"]);
});

test("同一份再读一遍，没有新的一拍；正亮着的那一章改好了，只把记号落下", () => {
  const first = beatsSince(cursorOf(review()), review({ step: "revising", at: "c3" }));
  assert.deepEqual(shown(first.beats), ["c3/1"]);
  assert.deepEqual(beatsSince(first.cursor, review({ step: "revising", at: "c3" })).beats, []);
  const landed = beatsSince(first.cursor, review({ step: "revising", at: "c3", round: 1, fixes: [fix(3, 1)] }));
  assert.deepEqual(shown(landed.beats), ["c3/1+1"]);
});

test("说要改了、还没说改哪一章：不乱亮", () => {
  assert.deepEqual(beatsSince(cursorOf(review()), review({ step: "revising" })).beats, []);
});

test("打开时已经在审：从现在的地方接；早就审完的不放", () => {
  const { play, seen, now } = start();
  play.observe([review({ id: "old", state: "done", fixes: [fix(1, 1)] }), review({ step: "revising", at: "c4", round: 1, fixes: [fix(2, 1), fix(3, 1)] })]);
  assert.deepEqual(seen, ["c4/1"]);
  assert.deepEqual(now().queue, []);
});

test("还没看到在跑就审完了：照样从头放一遍，放完才收", () => {
  const { play, time, seen } = start();
  play.observe([]);
  play.observe([review({ state: "done", round: 1, fixes: [fix(2, 1), fix(3, 1)] })]);
  time.run(9000);
  assert.deepEqual(seen, ["整段/1", "c2/1+1", "c3/1+1", "完"]);
});

test("在跑的时候停在现在这一拍等着，不自己收", () => {
  const { play, time, seen } = start();
  play.observe([]);
  play.observe([review()]);
  time.run(60000);
  assert.deepEqual(seen, ["整段/1"]);
});

test("他点了停、断了：马上收，不接着放", () => {
  for (const state of ["stopped", "failed", "interrupted"]) {
    const { play, seen, now } = start();
    play.observe([]);
    play.observe([review()]);
    play.observe([review({ state, round: 1, fixes: [fix(2, 1)] })]);
    assert.equal(now(), null);
    assert.deepEqual(seen, ["整段/1", "完"]);
  }
});

test("停了以后接着审：从现在的地方接", () => {
  const { play, seen } = start();
  play.observe([review({ state: "stopped", round: 1, fixes: [fix(2, 1)] })]);
  play.observe([review({ round: 1, fixes: [fix(2, 1)] })]);
  assert.deepEqual(seen, ["整段/2"]);
});

test("直接看结果：这一次后来再有什么都不放；下一次照放。放着时又审起的一次，排在后面", () => {
  const { play, time, seen, now } = start();
  play.observe([]);
  play.observe([review()]);
  play.skip();
  play.observe([review({ step: "revising", at: "c2" })]);
  play.observe([review({ state: "done", fixes: [fix(2, 1)] })]);
  assert.equal(now(), null);
  const done = review({ state: "done", fixes: [fix(2, 1)] });
  play.observe([done, review({ id: "w" })]);
  play.observe([done, review({ id: "w", state: "done" }), review({ id: "x" })]);
  assert.equal(now().id, "w");
  time.run(3000);
  assert.equal(now().id, "x");
  assert.deepEqual(seen, ["整段/1", "完", "整段/1", "完", "整段/1"]);
});

test("减少动态效果：什么都不放", () => {
  const { play, seen } = start(true);
  play.observe([review()]);
  play.observe([review({ step: "revising", at: "c2" })]);
  assert.deepEqual(seen, []);
});

test("积得多就放快：四十章也在二十秒里放完，一章不少于四分之一秒", () => {
  const beats = Array.from({ length: 40 }, (_, i) => ({ whole: false, fixes: ["x"], at: "c" + i }));
  const all = beats.map((b, i) => dwellOf(b, 39 - i));
  assert.ok(all.reduce((a, b) => a + b) < 20000);
  assert.ok(Math.min(...all) >= 250);
});

test("放着的时候整次撤没了：收掉，不停在那里", () => {
  const { play, seen, now } = start();
  play.observe([]);
  play.observe([review()]);
  play.observe([]);
  assert.equal(now(), null);
  assert.deepEqual(seen, ["整段/1", "完"]);
});
