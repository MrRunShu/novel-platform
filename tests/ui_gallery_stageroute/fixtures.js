// 把 story.js 里的例子拼成后端 GET /cards/{卡}/route 的样子，再摆成一种一种情况。
import { ASIDES, CHAPTERS, LINES, LINE_COLORS, PREMISE, SEEDS, SHORT_PREMISE, STAGES } from "./story.js";

const person = (name) => ({ ref: "person:" + name, name });
const seedOf = (id) => SEEDS.find((f) => f.id === id);
const said = (f) => ({ id: f.id, what: f.what });

function step(id, stageId, over) {
  return { id, stage_id: stageId, event: "", event_short: "", choice: "", options: [], result: "", situation: "", line_id: null, kinds: [], viewpoint: "", aside: false, turning: false, advance: false, noted: false, uses: [], new: [], plants: [], closes: [], recalls: [], ...over };
}

function pointsOf(no, [stage, title, event, more]) {
  const stageId = "s" + stage;
  const closing = SEEDS.filter((f) => f.closed === no).map(said);
  const main = step("p" + no, stageId, { event, event_short: title, choice: more.choice || "", options: more.options || [], turning: !!more.turning, advance: !!more.rise, line_id: more.line || null, closes: closing });
  const asides = ASIDES.map((q, i) => ({ ...q, i })).filter((q) => q.at === no);
  return [main, ...asides.map((q) => step("a" + q.i, stageId, { aside: true, noted: true, event: q.text + "。", event_short: q.text, kinds: q.kinds, viewpoint: q.viewpoint || "", result: q.effect || "", line_id: q.line || null, plants: q.seed ? [said(seedOf(q.seed))] : [], uses: (q.people || []).map(person) }))];
}

// done 写完几章，stages 定了几张阶段卡；extra 是后面还没写完的几章 [{ status, points: 有没有定好写什么 }]
export function routeOf({ done, stages, extra = [], ended = false, outcomes = [] }) {
  const written = CHAPTERS.slice(0, done);
  const total = written.concat(CHAPTERS.slice(done, done + extra.length));
  const steps = total.flatMap((c, i) => (i >= done && extra[i - done].points === false ? [] : pointsOf(i + 1, c)));
  const chapters = total.map(([stage, title, , more], i) => {
    const own = steps.filter((s) => s.id === "p" + (i + 1) || (s.aside && ASIDES[+s.id.slice(1)].at === i + 1));
    return { id: "c" + (i + 1), no: i + 1, title: i < done ? title : "", story: "", status: i < done ? "done" : extra[i - done].status, stage_id: "s" + stage, step_ids: own.map((s) => s.id), people: (more.people || ["林烬"]).map(person), ends_stage: false };
  });
  const last = {};
  chapters.slice(0, done).forEach((c) => c.people.forEach((p) => (last[p.ref] = { chapter_id: c.id, no: c.no })));
  return {
    stages: STAGES.slice(0, stages).map((s, i) => {
      const over = i < stages - 1 || ended;
      const at = CHAPTERS.findIndex((c) => c[0] === i + 1 && c[3].turning);
      return { id: "s" + (i + 1), n: i + 1, refs: i === 2 ? ["seed:debt", "person:莎莎"] : [], ...s, turns: s.turns.map((text) => ({ text, chapter_id: at >= 0 && at < done ? "c" + (at + 1) : null })), ending: s.ending, outcome: (over && outcomes[i]) || "", after: over ? s.after : "", ended: over };
    }),
    steps,
    chapters,
    names: { "seed:debt": "欠薇薇安一份人情", "person:莎莎": "莎莎" },
    last_seen: last,
  };
}

const seedsOn = (line, done) => ASIDES.filter((q) => q.line === line && q.seed && q.at <= done).map((q) => ({ id: q.seed, plantStepId: "a0", plantText: seedOf(q.seed).what, closeStepId: null, closeText: "" }));
const linesFor = (done) => LINES.map((l) => ({ ...l, seeds: seedsOn(l.id, done) }));

// 很多条故事线：前面的插曲一条归一条，照画布的摆法
const NAMES = ["莎莎", "米薇尔一家", "欠薇薇安的人情", "四位神", "苏清月找英雄", "张老三", "伊芙琳的来历", "联盟的矿", "第一场考核", "蓝星集市", "悬赏", "看热闹的点数", "精灵村的粮", "三区的人"];
function manyLines() {
  const lines = [...linesFor(26), ...NAMES.map((name, i) => ({ id: "m" + i, name, color: LINE_COLORS[i % LINE_COLORS.length], intro: "例子：书写长以后，慢慢多出来的一条线。", seeds: [] }))];
  const route = routeOf({ done: 26, stages: 3 });
  route.steps.filter((s) => s.aside).slice(0, NAMES.length).forEach((s, i) => (s.line_id = s.line_id || "m" + i));
  return { route, lines };
}

const plain = (o, more = {}) => ({ premise: PREMISE, lines: linesFor(o.done), route: routeOf(o), ...more });
const OUTCOMES = ["没办成，却得了别的", "办成了，还多得了别的", "办成了，但有代价", "办成了，但有代价", "办成了，还多得了别的"];

// 名字 → { title, 组件的输入, open 一上来撑开哪一截, act 摆好以后替作者点一下什么（选择器） }
export const CASES = {
  empty: { title: "刚建好，只有起点", ...plain({ done: 0, stages: 0 }), premise: SHORT_PREMISE },
  draft: { title: "正在右边定第一张阶段卡", ...plain({ done: 0, stages: 0 }), draft: { kind: "stage", name: "流民营地" } },
  fresh: { title: "定了第一张，一章没写", ...plain({ done: 0, stages: 1 }), draft: { kind: "chapter", name: "" } },
  closed: { title: "平时：两张写完，该定下一张", ...plain({ done: 26, stages: 2, ended: true }) },
  closed3: { title: "平时：第三张刚定", ...plain({ done: 26, stages: 3 }) },
  outcome: { title: "终点标着结果是哪一种", ...plain({ done: 26, stages: 3, outcomes: OUTCOMES }) },
  open2: { title: "撑开中间一截", ...plain({ done: 26, stages: 3 }), open: "s2:1" },
  open3: { title: "定这一章", ...plain({ done: 26, stages: 3 }), draft: { kind: "chapter", name: "" } },
  turn: { title: "下一章是转折点", ...plain({ done: 4, stages: 1 }), draft: { kind: "turn", name: "" } },
  writing: { title: "正在写一章", ...plain({ done: 26, stages: 3, extra: [{ status: "partial" }] }), writing: "c27", open: "s3:1" },
  broken: { title: "写到一半断了", ...plain({ done: 26, stages: 3, extra: [{ status: "partial" }] }), open: "s3:1" },
  planned: { title: "定好了还没写；后面空着一章", ...plain({ done: 26, stages: 3, extra: [{ status: "planned" }, { status: "planned", points: false }] }), open: "s3:1" },
  aside: { title: "点了一条插曲", ...plain({ done: 26, stages: 3 }), open: "s2:1", act: ".sr-aside:has-text('饭桌上讲起')" },
  chapter: { title: "点了一章", ...plain({ done: 26, stages: 3 }), open: "s2:1", act: "[data-chapter='c14']" },
  stage: { title: "点了一张阶段卡", ...plain({ done: 26, stages: 3 }), open: "s2:1", act: ".sr-rule" },
  hover: { title: "停在一条故事线上", ...plain({ done: 26, stages: 3 }), open: "s2:1" },
  lines: { title: "很多条故事线", ...plain({ done: 26, stages: 3 }), ...manyLines(), open: "s2:1" },
  long: { title: "六张阶段卡、八十多章", ...plain({ done: 84, stages: 6 }) },
  longmid: { title: "很长，撑开中间", ...plain({ done: 84, stages: 6 }), open: "s3:1" },
  longopen: { title: "很长，撑开最后一截", ...plain({ done: 84, stages: 6 }), open: "s6:2" },
  all: { title: "很长，全部撑开", ...plain({ done: 84, stages: 6 }), open: "*" },
  low: { title: "压矮：在看一章", ...plain({ done: 26, stages: 3 }), size: "low", reading: "c22" },
  lowwrite: { title: "压矮：正在写", ...plain({ done: 26, stages: 3, extra: [{ status: "partial" }] }), size: "low", writing: "c27" },
  lowlong: { title: "压矮：很长", ...plain({ done: 84, stages: 6 }), size: "low" },
  off: { title: "收起", ...plain({ done: 26, stages: 3 }), size: "off" },
  done: { title: "整张卡写完", ...plain({ done: 48, stages: 3, ended: true }), finished: true },
};
