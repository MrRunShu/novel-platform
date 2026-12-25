// 故事卡页中间内容区的演示页：每种情况摆一个，数据全是写死的。只用来看效果和跑检查，不进正式软件。
// 组件抛出来的动作落到写死的数据上，好让演示页能点；点了什么记在右下角那块黑底的小字里。
import { createApp, reactive, ref } from "vue";
import CardPage, { emptyView } from "../../frontend/js/cardpage/CardPage.js";
import NextBar from "../../frontend/js/cardpage/NextBar.js";
import WritingProcess from "../../frontend/js/cardpage/WritingProcess.js";
import { nextStep } from "../../frontend/js/cardpage/nextStep.js";
import { nextLineColor } from "../../frontend/js/ui/linePalette.js";
import { installUiScale } from "../../frontend/js/uiScale.js";
import { DRAFT_PREMISE, blankCard, chapterDetail, draftStages, mainCard, manyCard, reviewCard } from "./fixtures.js";

const WIDE = 1076; // 1600 宽窗口里中间内容区的宽
const NARROW = 860; // 侧栏展开时

const log = ref([]);
const note = (who, name, payload) => {
  log.value = [...log.value, who + " " + name + (payload === undefined ? "" : " " + JSON.stringify(payload))].slice(-6);
};

function demo(name, title, data, view = {}, more = {}) {
  const s = reactive({ name, title, width: WIDE, loading: false, error: "", ...data, view: { ...emptyView(), ...view }, ...more });
  const stage = (id) => s.stages.find((x) => x.id === id) || s.draft?.stages.find((x) => x.id === id);
  const step = (id) => s.steps.find((x) => x.id === id) || s.draft?.stages.flatMap((g) => g.steps).find((x) => x.id === id);
  const editStep = (target, field, value) => {
    if (field === "resultText") target.result.text = value;
    else if (field === "extraText") target.result.extra = value;
    else target[field] = value;
  };
  const doing = {
    "edit-card": (a) => (s.card[a.field] = a.value),
    "edit-stage": (a) => (stage(a.stageId)[a.field] = a.value),
    "edit-draft-stage": (a) => (stage(a.stageId)[a.field] = a.value),
    "edit-step": (a) => editStep(step(a.stepId), a.field, a.value),
    "edit-draft-step": (a) => editStep(step(a.stepId), a.field, a.value),
    "edit-chapter": (a) => (s.chapters.find((c) => c.id === a.chapterId)[a.field] = a.value),
    "edit-paragraph": (a) => {
      const paras = s.chapterDetail.text.split(/\n+/).filter((p) => p.trim());
      paras[a.index] = a.value;
      s.chapterDetail.text = paras.join("\n\n");
    },
    "confirm-rewrite": (a) => (stage(a.stageId).rewritten = []),
    "stage-checked": (a) => (stage(a.stageId).needsCheck = false),
    "stage-range": (a) => {
      const at = s.stages.findIndex((x) => x.id === a.stageId);
      s.steps.forEach((x, i) => {
        const no = i + 1;
        if (no >= a.first && no <= a.last) x.stageId = a.stageId;
        else if (x.stageId === a.stageId) x.stageId = s.stages[no < a.first ? at - 1 : at + 1].id;
      });
    },
    inbox: (a) => {
      const item = s.inbox.find((x) => x.id === a.id);
      if (a.answer.picks) {
        item.groups.forEach((g) => (g.items = g.items.filter((it) => !a.answer.picks.includes(it.id))));
        item.groups = item.groups.filter((g) => g.items.length);
        if (item.groups.length) return;
      }
      s.inbox = s.inbox.filter((x) => x.id !== a.id);
    },
    "suggest-choices": () => ["跳进湖里捞阿克娅", "回镇上搬救兵", "假装没看见"],
    "add-setting": (a) => s.card.settings.push(s.settingOptions.find((o) => o.ref === a.ref)),
    "assign-line": (a) => a.stepIds.forEach((id) => (step(id).lineId = a.lineId || "")),
    "create-line": (a) => {
      const line = { id: "new" + s.lines.length, name: a.name, intro: a.intro, color: nextLineColor(s.lines.map((l) => l.color)), seeds: [] };
      s.lines = [...s.lines, line];
      a.stepIds.forEach((id) => (step(id).lineId = line.id));
    },
    "split-stage": (a) => {
      const at = s.steps.findIndex((x) => x.id === a.stepId);
      const old = s.steps[at].stageId;
      const fresh = { id: "p" + s.stages.length, name: "另起的一张", intro: "", leadIn: "", by: "ai", rewritten: ["name"] };
      s.stages.splice(s.stages.findIndex((x) => x.id === old) + 1, 0, fresh);
      for (let i = at; i < s.steps.length && s.steps[i].stageId === old; i++) s.steps[i].stageId = fresh.id;
    },
    "stage-save": (a) => {
      s.stages.push({ id: "b" + s.stages.length, name: "", intro: "", premise: a.premise, leadIn: "", by: "author" });
    },
    "stage-expand": (a) => (s.draft = { state: "expanding", premise: a.premise, progress: 1 }),
    stop: () => (s.draft = null),
    "draft-drop": () => (s.draft = { state: "idle", premise: s.draft.premise }),
    "draft-accept": () => {
      s.draft.stages.forEach((g) => {
        s.stages.push({ id: g.id, name: g.name, intro: g.intro, estChapters: g.estChapters, leadIn: "", by: "ai" });
        g.steps.forEach((x) => s.steps.push({ ...x, stageId: g.id, written: null }));
      });
      s.draft.state = "accepted";
    },
  };
  // 等一会儿才有结果；带「错」字的、或者测试点名要失败的（__failNext = 原因）就失败
  s.perform = (a) =>
    new Promise((resolve, reject) =>
      setTimeout(() => {
        const reason = window.__failNext || (JSON.stringify(a).includes("错") ? "保存失败：连不上本机服务。" : "");
        window.__failNext = "";
        note(name, "perform", a);
        if (reason) return reject(new Error(reason));
        resolve(doing[a.type]?.(a));
      }, 120),
    );
  s.act = (a) => note(name, "act", a);
  // 换一张卡：同一个页面组件，数据换掉
  s.swap = (more) => Object.assign(s, more, { view: emptyView() });
  // 演示：AI 展开完了，出草稿
  s.finishExpand = () => (s.draft = { state: "draft", premise: s.draft?.premise || DRAFT_PREMISE, stages: draftStages(3) });
  return s;
}

const App = {
  components: { CardPage, NextBar, WritingProcess },
  setup() {
    const only = new URLSearchParams(location.search).get("case") || "";
    const half = () => {
      const m = mainCard();
      Object.assign(m.chapters[14], { status: "half", words: 1180 });
      return m;
    };
    const scenes = [
      demo("main", "一打开：卡纲、阶段卡、章和待处理", mainCard()),
      demo("narrow", "侧栏展开时（内容区 860 宽）", mainCard(), {}, { width: NARROW }),
      demo("blank", "空白卡", blankCard()),
      demo("review", "推演完成、未分章、整张待确认；有 AI 重写、待检查的阶段卡", reviewCard(), { route: "mini" }),
      demo("stage", "展开一张阶段卡", mainCard(), { stageId: "z2" }),
      demo("stage-multi", "一步跨几章（④）；有 AI 重写、待检查的提示", (() => {
        const m = mainCard();
        Object.assign(m.stages[3], { rewritten: ["name", "intro"], needsCheck: true });
        m.steps[13].outOfDate = true;
        return m;
      })(), { stageId: "z4" }),
      demo("compose", "加一张：写梗概", mainCard(), { stageId: "new" }),
      demo("expanding", "加一张：展开中", { ...mainCard(), draft: { state: "expanding", premise: DRAFT_PREMISE, progress: 2 } }, { stageId: "new" }),
      demo("expand-failed", "加一张：展开出错", { ...mainCard(), draft: { state: "failed", premise: DRAFT_PREMISE, error: "展开中断：AI 额度已用完。梗概已保留。" } }, { stageId: "new" }),
      demo("draft", "草稿（三张）", { ...mainCard(), draft: { state: "draft", premise: DRAFT_PREMISE, stages: draftStages(3) } }, { stageId: "new" }),
      demo("draft-empty", "草稿：AI 一张都没给", { ...mainCard(), draft: { state: "draft", premise: DRAFT_PREMISE, stages: [] } }, { stageId: "new" }),
      demo("route", "摊开剧情路线图（调整走向、插入变故的表单从这里进）", mainCard(), { route: "open", stepId: "s1" }),
      demo("chapter", "看一章：生成中断", { ...half(), chapterDetail: chapterDetail("half") }, { chapterId: "c15" }),
      demo("chapter-thinking", "看一章：AI 正在想", { ...half(), chapterDetail: chapterDetail("thinking"), run: { kind: "write", state: "running", n: 15, phase: "thinking" } }, { chapterId: "c15" }),
      demo("chapter-checking", "看一章：正在检查", { ...half(), chapterDetail: chapterDetail("checking"), run: { kind: "write", state: "running", n: 15, phase: "checking" } }, { chapterId: "c15" }),
      demo("chapter-done", "看一章：写完；章纲", { ...mainCard(), chapterDetail: chapterDetail("done", "c14") }, { chapterId: "c14", tab: "outline" }),
      demo("chapter-none", "看一章：未写，先到章纲", { ...mainCard(), chapterDetail: chapterDetail("none", "c16") }, { chapterId: "c16", tab: "outline" }),
      demo("chapter-loading", "看一章：正在读取", mainCard(), { chapterId: "c14" }),
      demo("chapter-error", "看一章：读取失败", { ...mainCard(), chapterDetail: { chapterId: "c14", error: "读取失败：连不上本机服务。已有的内容不受影响。" } }, { chapterId: "c14" }),
      demo("many", "很多：12 张阶段卡、100 步、40 章、待处理 30 条，字都很长", manyCard()),
      demo("many-stage", "很多：展开一张", manyCard(), { stageId: "m11" }),
      demo("many-chapter", "很多：看一章，正文很长", { ...manyCard(), chapterDetail: { ...chapterDetail("done", "h3"), text: Array.from({ length: 60 }, (_, i) => "第 " + (i + 1) + " 段。" + "正文写得很长。".repeat(30)).join("\n\n") } }, { chapterId: "h3" }),
      demo("lines-tight", "相邻几步各起一条线、线名很长：名字不能压在一起", (() => {
        const m = mainCard();
        ["l5", "l4", "l1"].forEach((id, i) => (m.steps[i].lineId = id));
        return m;
      })()),
      demo("pushing", "AI 正在推演：底条", { ...reviewCard(), run: { kind: "push", state: "running" } }, { route: "open" }),
      demo("loading", "整页：正在读取", { ...mainCard(), card: null }, {}, { short: true }),
      demo("error", "整页：读取失败", mainCard(), {}, { error: "读取失败：连不上本机服务。", short: true }),
    ].filter((s) => !only || s.name === only);
    const small = !only || only === "small";
    const m = mainCard();
    const plans = [
      ["空白卡", nextStep({ ...blankCard(), todoCount: 0, viewing: null })],
      ["等作者选", nextStep({ ...reviewCard(), run: { kind: "push", state: "waiting" }, todoCount: 3, viewing: null })],
      ["推完、有没处理的", nextStep({ ...reviewCard(), todoCount: 9, viewing: null })],
      ["没分章", nextStep({ ...reviewCard(), card: { phase: "unplanned" }, todoCount: 0, viewing: null })],
      ["该写下一章", nextStep({ ...m, todoCount: 7, viewing: null })],
      ["章名很长", nextStep({ ...m, chapters: m.chapters.map((c) => (c.no === 15 ? { ...c, title: "一个特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别特别长的章名" } : c)), todoCount: 0, viewing: null })],
    ];
    const processes = [
      ["正在想", chapterDetail("thinking").process],
      ["正在检查", chapterDetail("checking").process],
      ["正在修改 3 处", { ...chapterDetail("done").process, phase: "revising" }],
      ["生成中断", chapterDetail("half").process],
      ["写完", chapterDetail("done").process],
      ["写完，没有改动", { ...chapterDetail("done").process, changed: [], found: [] }],
    ];
    return { scenes, small, plans, processes, log, note, blankCard, mainCard };
  },
  template: `
  <div class="ui-root ui-on-card g-page">
    <h1>故事卡页演示页</h1>
    <div v-for="s in scenes" :key="s.name" class="g-case" :data-case="s.name"><h3>{{ s.title }}（{{ s.name }}）</h3>
      <div class="g-row"><button v-if="s.name === 'expanding' || s.name === 'compose'" type="button" class="ui-b2 ui-b2--s" data-act="finish-expand" @click="s.finishExpand()">演示：AI 展开完了</button>
        <button v-if="s.name === 'review'" type="button" class="ui-b2 ui-b2--s" data-act="start-push" @click="s.run = { kind: 'push', state: 'running' }">演示：AI 开始推演</button>
        <button v-if="s.name === 'compose'" type="button" class="ui-b2 ui-b2--s" data-act="other-card" @click="s.swap(blankCard())">演示：换到空白卡</button>
        <button v-if="s.name === 'compose'" type="button" class="ui-b2 ui-b2--s" data-act="first-card" @click="s.swap(mainCard())">演示：换回来</button></div>
      <div class="g-frame" :class="{ 'g-frame--short': s.short }" :style="{ width: s.width + 'px' }">
        <CardPage v-model:view="s.view" :card="s.card" :cards="s.cards" :stages="s.stages" :steps="s.steps" :chapters="s.chapters" :lines="s.lines" :run="s.run" :inbox="s.inbox" :draft="s.draft"
                  :chapter-detail="s.chapterDetail" :setting-options="s.settingOptions" :loading="s.loading" :error="s.error" closable :perform="s.perform"
                  @act="s.act" @go="note(s.name, 'go', $event)" @close="note(s.name, 'close')" @retry="note(s.name, 'retry')" />
      </div>
    </div>

    <template v-if="small">
      <div class="g-case" data-case="small">
        <h3>底条「下一步」（NextBar）</h3>
        <div v-for="p in plans" :key="p[0]" style="width:1076px"><NextBar :plan="p[1]" :act="(a) => note('next', 'act', a)" /></div>
        <h3>写章过程（WritingProcess）</h3>
        <div class="g-row"><div v-for="p in processes" :key="p[0]" class="g-pad" style="width:500px" :data-process="p[0]"><div class="cp"><WritingProcess :process="p[1]" /></div></div></div>
      </div>
    </template>
    <pre class="g-log" aria-hidden="true">{{ log.join('\\n') }}</pre>
  </div>`,
};

installUiScale();
const app = createApp(App);
app.config.errorHandler = (error) => {
  // 组件里抛的错要让检查脚本看得见
  console.error(error);
  window.__galleryErrors = [...(window.__galleryErrors || []), String(error)];
};
app.config.warnHandler = (message) => {
  window.__galleryWarnings = [...(window.__galleryWarnings || []), message];
};
app.mount("#app");
window.__galleryReady = true;
