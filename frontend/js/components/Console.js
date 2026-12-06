import { computed, onMounted, reactive, ref, watch } from "vue";
import InPlaceText from "./InPlaceText.js";
import PendingItems from "./lines/PendingItems.js";
import PersonPicker from "./PersonPicker.js";
import { api, errorText } from "../api.js";
import { hasIdeaDraft, heldBodyCount, saveIdeaDraft, sendIdea } from "../annotations.js";
import { CONSOLE, LINES } from "../labels.js";
import { lineVars } from "../lines/lineColors.js";
import { chat, refreshSuggestions, setQuote } from "../stores/chat.js";

// 卡纲、卷纲的控制台（画布 Write / Volume）：一个大字、一排胶囊、一块最高 200 的详情区；卡和卷共用，
// 两者只在 KINDS 这张表和 labels.js 的 CONSOLE 上不同。一眼看到状态，每一项直接点、直接改；
// 双击控制台的空白处、或点大字右边的 ›，发出 open-text，由页面带去原来的文字页。
// 作者填的格子（想法、挂的线、人物、答案）都经 consoleUrl 保存，保存后发出 saved，页面重新取数据再把新值传回来。
// "故事线"页签里除了挂着的线，还有这张卡上待确认的新线候选（pendingLines），就地采纳 / 拒绝；采纳后它变成普通的线（胶囊），
// 聊天里采纳也会走到这里：名字表跟着 chat.suggestTick 重取。
// "故事线"页签另外只读地列出这张卡各章计划里涉及的线（chapters 来自页面），"人物"页签只列这张卡已有的人物，
// 要加人从"＋ 加人物"的选人弹层（PersonPicker）里选。
// "伏笔 N"页签（只有卡）：全书已埋、还没收的伏笔，每笔写埋在哪，标出规划里计划在这张卡收的（AI 色）；数据来自 seedsUrl，只读。
const KINDS = {
  // linesField：线挂在哪一格；pack：把"挂着的线"变成那一格要的形状
  card: { linesField: "attached_lines", pack: (list) => list.map(({ line_id, kind }) => ({ line_id, kind })), people: true, plan: true },
  volume: { linesField: "line_ids", pack: (list) => list.map((l) => l.line_id), people: false, plan: false },
};

export default {
  components: { InPlaceText, PendingItems, PersonPicker },
  props: {
    novelId: { type: String, required: true },
    kind: { type: String, required: true }, // card | volume
    title: { type: String, required: true }, // 引用时带给聊天的名字
    target: { type: String, required: true }, // 引用时的 ref
    scope: { type: String, required: true }, // 这一页的聊天对话（"我的想法"的"发送给 AI"发到这里）
    accent: { type: String, default: "camel" },
    consoleUrl: { type: String, required: true }, // PUT 想法、线、人物、答案的接口
    planUrl: { type: String, default: "" }, // 卡的计划接口（"AI 的规划"用）
    seedsUrl: { type: String, default: "" }, // 卡的伏笔接口（"伏笔 N"用，只有卡）
    big: { type: String, default: "" }, // 大字：卡的核心、卷的基调
    endpoint: { type: String, default: null }, // 终点；不是 null 才显示（只有卡有）
    idea: { type: String, default: "" },
    lines: { type: Array, default: () => [] }, // 挂着的线：卡是 [{line_id, kind}]，卷是线 id
    pendingLines: { type: Array, default: () => [] }, // 这张卡上待确认的新线 [{id, name, role, kind}]（只有卡）
    people: { type: Array, default: () => [] }, // 对应的人物 id（只有卡）
    chapters: { type: Array, default: null }, // 这张卡的章表（只有卡）；null 是还没取到
    questions: { type: Array, default: () => [] }, // [{q, a}]，a 为空就是待回答
    story: { type: String, default: "" }, // 卡的故事介绍
    saveBig: { type: Function, required: true }, // (text) => Promise
    saveEndpoint: { type: Function, default: null },
    planKey: { type: String, default: "" }, // 变了就是规划被换了（重新规划、拒绝还原）：开着"AI 的规划"就重取
    canReplan: Boolean, // 章表能重新规划：规划之后设定改过的提示旁才放"重新规划"
    onFocusMode: Function, // 给了就在右上多一个"聚焦模式"（只有卡）
    empty: Boolean, // 还没有内容（空卡）：大字和终点的位置换成 empty 插槽（"让 AI 提几个方向"），下面的"我的想法"等照旧
  },
  emits: ["saved", "open-lines", "open-text", "replan"],
  setup(props, { emit }) {
    const cfg = KINDS[props.kind];
    const text = CONSOLE[props.kind];
    const open = ref("mine");
    const error = ref("");

    // ---- 要显示名字的东西：线（名字、颜色序号）、人物 ----
    const lineList = ref([]);
    const peopleList = ref([]);
    async function loadNames() {
      const base = `/novels/${encodeURIComponent(props.novelId)}`;
      try {
        lineList.value = await api("GET", `${base}/lines`);
        // 派系是人物的分组：docs 里派系带 people，设定没有
        if (cfg.people) peopleList.value = (await api("GET", `${base}/docs`)).flatMap((d) => (d.people ?? []).map((p) => ({ id: p.id, name: p.name, tags: p.tags ?? [], faction: d.name })));
      } catch (e) {
        error.value = errorText(e);
      }
    }
    onMounted(loadNames);
    watch(() => chat.suggestTick, loadNames);
    // 挂了刚建的线、世界观里新加了人，名字表要跟上
    watch(() => [props.lines, props.people], () => {
      const known = new Set(lineList.value.map((l) => l.id));
      const knownPeople = new Set(peopleList.value.map((p) => p.id));
      if (attached.value.some((a) => !known.has(a.line_id)) || people.value.some((id) => !knownPeople.has(id))) loadNames();
    });

    const attached = computed(() => props.lines.map((l) => (typeof l === "string" ? { line_id: l, kind: "" } : l)));
    const chips = computed(() =>
      attached.value.flatMap((a) => {
        const line = lineList.value.find((l) => l.id === a.line_id);
        // 聊天里提的新线已经挂在卡上但还没被确认：也画出来（虚线、"待确认"），点 × 就是取消挂载
        return line ? [{ id: a.line_id, name: line.name, act: a.kind, vars: lineVars(line.serial), pending: line.state !== "" }] : [];
      }),
    );
    const candidates = computed(() => props.pendingLines.map((l) => ({ id: l.id, kind: "line", name: l.name, tag: l.kind, text: l.role, note: "" })));
    // 采纳 / 拒绝之后：名字表重取（采纳的线成了胶囊），页面重取这张卡（挂着的线、待确认的线都在卡的数据里）
    const candidatesDone = () => {
      loadNames();
      emit("saved");
    };

    // 章里涉及的线：每章计划里的线合并去重，只读；作者已经挂着的、待确认的新线（候选里已列）不重复
    const chapterLines = computed(() => {
      const hung = new Set(attached.value.map((a) => a.line_id));
      const byLine = new Map();
      for (const c of props.chapters ?? []) {
        for (const l of c.lines ?? []) {
          if (l.state || hung.has(l.line_id)) continue;
          const row = byLine.get(l.line_id) ?? { id: l.line_id, name: l.name, vars: lineVars(l.serial), kinds: [], positions: [] };
          if (l.kind && !row.kinds.includes(l.kind)) row.kinds.push(l.kind);
          if (!row.positions.includes(c.position)) row.positions.push(c.position);
          byLine.set(l.line_id, row);
        }
      }
      return [...byLine.values()].map((r) => ({ ...r, act: r.kinds.join("、"), from: CONSOLE.fromChapters(r.positions) }));
    });
    const chaptersReady = computed(() => props.kind !== "card" || props.chapters !== null);

    // ---- 人物：只列这张卡已有的，要加从选人弹层里选 ----
    // 连点几个人时页面还没把新值传回来，所以自己留一份当前值；保存失败就退回页面给的值
    const people = ref([...props.people]);
    watch(() => props.people, (v) => (people.value = [...v]));
    const pickerOpen = ref(false);
    const peopleById = computed(() => new Map(peopleList.value.map((p) => [p.id, p])));
    const chosen = computed(() => people.value.flatMap((id) => (peopleById.value.has(id) ? [peopleById.value.get(id)] : [])));
    // 各章计划"点名的设定"里指向人物的（ref 形如 person:<id>）
    const plannedPeople = computed(() => [...new Set((props.chapters ?? []).flatMap((c) => (c.needs ?? []).map((n) => n.ref).filter((r) => r.startsWith("person:") && !r.includes("#")).map((r) => r.slice(7))))]);

    // ---- 保存 ----
    async function put(fields) {
      error.value = "";
      try {
        await api("PUT", props.consoleUrl, fields);
        emit("saved");
        refreshSuggestions(); // 改了想法就认可了这张卡：聊天里的建议卡跟着消失；只答问题、挂人挂线不认可，它还在
        return true;
      } catch (e) {
        error.value = errorText(e);
        return false;
      }
    }
    const dropLine = (id) => put({ [cfg.linesField]: cfg.pack(attached.value.filter((a) => a.line_id !== id)) });
    async function setPeople(next) {
      people.value = next;
      if (!(await put({ people: next }))) people.value = [...props.people];
    }
    const addPerson = (id) => !people.value.includes(id) && setPeople([...people.value, id]);
    const dropPerson = (id) => setPeople(people.value.filter((p) => p !== id));
    const quoteLine = (c) => setQuote({ ref: `line:${c.id}`, text: `线 · ${c.name}` });
    const quote = () => setQuote({ ref: props.target, text: `${props.title} · “${props.big || ""}”` });

    // ---- 我的想法：平时是渲染好的文字，点一下改，"保存"回去；"发送给 AI"把框里的字和没发的批注发进聊天 ----
    const mineEditing = ref(false);
    const mineDraft = ref("");
    const mineInput = ref(null);
    function mineStart() {
      mineDraft.value = props.idea;
      mineEditing.value = true;
      setTimeout(() => mineInput.value?.focus());
    }
    async function mineDone() {
      const value = mineDraft.value.trim();
      if (value === props.idea) return (mineEditing.value = false);
      if (!(await put({ idea: value }))) return;
      saveIdeaDraft(props.scope, value); // 存下的想法在发给 AI 之前是"想法未发送"（空的就没有）
      mineEditing.value = false;
    }
    const ideaUnsent = computed(() => hasIdeaDraft(props.scope));
    const heldBody = computed(() => heldBodyCount(props.scope));
    function mineSend() {
      const said = mineDraft.value.trim();
      if (!said) return;
      error.value = "";
      sendIdea(props.novelId, props.scope, said, (reason) => {
        error.value = reason;
        if (mineDraft.value === props.idea) mineDraft.value = said; // 这期间没写新的才放回去
      });
      mineDraft.value = props.idea; // 说出去的话不落库：框回到已保存的想法
    }

    // ---- 待回答：按问题在卡里的序号取，答完进"已回答"，点"改"回到输入框 ----
    const drafts = reactive({});
    const reopened = reactive({});
    const qRows = computed(() => props.questions.map((q, index) => ({ index, q: q.q, a: q.a })));
    const pending = computed(() => qRows.value.filter((r) => !r.a || reopened[r.index]));
    const answered = computed(() => qRows.value.filter((r) => r.a && !reopened[r.index]));
    function reopen(r) {
      drafts[r.index] = r.a;
      reopened[r.index] = true;
    }
    async function answer(r) {
      const value = (drafts[r.index] ?? "").trim();
      if (!value) return;
      if (await put({ answers: [{ index: r.index, answer: value }] })) {
        delete drafts[r.index];
        delete reopened[r.index];
      }
    }

    // ---- 伏笔：全书没收的伏笔，标出计划在这张卡收的；进页和规划换了就重取，胶囊上的数字要一直对 ----
    const seedList = ref([]);
    async function loadSeeds() {
      if (!cfg.plan || !props.seedsUrl) return;
      try {
        seedList.value = (await api("GET", props.seedsUrl)).unclosed;
      } catch (e) {
        error.value = errorText(e);
      }
    }
    onMounted(loadSeeds);
    watch(() => [props.planKey, props.seedsUrl], loadSeeds);

    // ---- AI 的规划：人物状态变化来自这张卡的计划（每次点开重新取） ----
    const shifts = ref([]);
    const resourceLines = ref([]);
    const staleNames = ref([]); // 规划之后改过的设定
    const inputsChanged = ref(false); // 规划之后作者改过规划的输入（回答、挂的线、想法、人物、卡纲）
    async function loadPlan() {
      if (!cfg.plan || !props.planUrl) return;
      try {
        const plan = await api("GET", props.planUrl);
        const position = Object.fromEntries(plan.chapters.map((c) => [c.id, c.position]));
        const names = Object.fromEntries(peopleList.value.map((p) => [p.id, p.name]));
        shifts.value = plan.shifts
          .filter((s) => s.kind === "person")
          .map((s) => ({ id: s.id, text: CONSOLE.shiftText(names[s.person_id] ?? "", s.before, s.after, position[s.chapter_id]) }));
        staleNames.value = plan.stale_by.map((s) => s.name);
        inputsChanged.value = !!plan.inputs_changed;
        resourceLines.value = plan.planned_resources.map((r, i) => ({ id: i, text: CONSOLE.resourceText(r.person, r.resource, r.kind, r.note, r.position) }));
      } catch (e) {
        error.value = errorText(e);
      }
    }
    watch(() => props.planKey, () => open.value === "plan" && loadPlan());
    function pick(id) {
      open.value = id;
      pickerOpen.value = false;
      error.value = "";
      if (id === "plan") loadPlan();
    }

    // 两种"规划过时"的原因同一行列出；章表已有写好的章就不能重新规划，"输入改过"那句也不说（设定已变只是提醒，照旧）
    const staleReasons = computed(() => [staleNames.value.length && CONSOLE.planStale(staleNames.value), inputsChanged.value && props.canReplan && CONSOLE.planInputsChanged].filter(Boolean));
    const caps = computed(() =>
      text.caps.map((c) => {
        const count = { lines: chips.value.filter((c) => !c.pending).length + candidates.value.length, people: people.value.length, questions: pending.value.length, seeds: seedList.value.length }[c.id] ?? 0;
        return { ...c, count: count || "", warn: c.id === "questions" || (c.id === "lines" && candidates.value.length > 0), on: open.value === c.id };
      }),
    );
    const hint = computed(() => text.caps.find((c) => c.id === open.value).hint);

    return {
      CONSOLE, LINES, text, cfg, open, error, caps, hint, chips, candidates, candidatesDone, chapterLines, chaptersReady, peopleList, chosen, plannedPeople, seedList, pickerOpen, addPerson, dropPerson, pick, put, dropLine, quoteLine, quote,
      mineEditing, mineDraft, mineInput, mineStart, mineDone, mineSend, heldBody, ideaUnsent, drafts, pending, answered, reopen, answer, shifts, resourceLines, staleReasons,
    };
  },
  template: `
    <section class="block block--preview console" :class="['block--' + accent, 'console--' + kind]" :aria-label="title + '控制台'" @dblclick="$emit('open-text')">
      <div class="block__bar">
        <span class="block__label">{{ text.kicker }}</span>
        <span class="block__actions" @dblclick.stop>
          <slot name="actions" />
          <button v-if="onFocusMode" type="button" class="soft-btn soft-btn--bold" :title="CONSOLE.focusTip" @click="onFocusMode">{{ CONSOLE.focus }}</button>
          <button type="button" class="soft-btn soft-btn--bold" @click="quote">{{ CONSOLE.quote }}</button>
        </span>
      </div>

      <div v-if="empty" @dblclick.stop><slot name="empty" /></div>
      <template v-else>
        <div class="console__big-row">
          <InPlaceText class="console__big" :value="big" :label="kind === 'card' ? CONSOLE.coreAria : CONSOLE.toneAria"
                       :placeholder="kind === 'card' ? CONSOLE.coreHolder : CONSOLE.toneHolder" :save="saveBig" />
          <button type="button" class="console__big-enter" :aria-label="text.openText" :title="text.openText" @click.stop="$emit('open-text')" @dblclick.stop>›</button>
        </div>
        <div v-if="endpoint !== null" class="console__end">
          <span class="console__end-k">{{ CONSOLE.endpoint }}</span>
          <InPlaceText class="console__end-v" :value="endpoint" :label="CONSOLE.endpointAria" :placeholder="CONSOLE.endpointHolder" :save="saveEndpoint" />
        </div>
      </template>

      <div class="console__caps" role="group" :aria-label="text.kicker" @dblclick.stop>
        <button v-for="c in caps" :key="c.id" type="button" class="console__cap" :class="{ 'console__cap--on': c.on }" :aria-pressed="c.on" @click="pick(c.id)">
          <span>{{ c.label }}</span><span v-if="c.count" class="console__badge" :class="{ 'console__badge--warn': c.warn }">{{ c.count }}</span>
        </button>
      </div>

      <div class="console__detail" @dblclick.stop>
        <div class="console__hint-row">
          <span class="block__label console__hint">{{ hint }}</span>
          <span v-if="open === 'mine' && ideaUnsent" class="pl-mk draft">{{ CONSOLE.mineUnsent }}</span>
        </div>

        <template v-if="open === 'mine'">
          <button v-if="!mineEditing" type="button" class="console__mine serif" :class="{ 'console__mine--empty': !idea }" :aria-label="CONSOLE.mineEdit" :title="CONSOLE.mineTip" @click="mineStart">{{ idea || CONSOLE.mineEmpty[kind] }}</button>
          <template v-else>
            <textarea ref="mineInput" v-model="mineDraft" class="console__mine-edit" :aria-label="CONSOLE.mineAria" :placeholder="CONSOLE.mineHolder[kind]"></textarea>
            <div class="console__mine-foot">
              <p v-if="heldBody" class="console__mine-held" role="status">{{ CONSOLE.mineHeld(heldBody) }}</p>
              <span class="console__mine-btns">
                <button type="button" class="soft-btn console__done" @click="mineDone">{{ CONSOLE.mineSave }}</button>
                <button type="button" class="honey console__done" :disabled="!mineDraft.trim()" :title="CONSOLE.mineSendTip" @click="mineSend">{{ CONSOLE.mineSend }}</button>
              </span>
            </div>
          </template>
        </template>

        <template v-else-if="open === 'lines'">
          <div class="console__chips">
            <span v-for="c in chips" :key="c.id" class="console__chip" :class="{ 'console__chip--pending': c.pending }" :style="c.vars">
              <span class="console__chip-tag" aria-hidden="true"></span>
              <span class="serif" :title="c.name">{{ c.name }}</span><span v-if="c.act" class="console__chip-act">· {{ c.act }}</span>
              <span v-if="c.pending" class="console__chip-act">{{ LINES.chapterLines.pending }}</span>
              <button v-if="!c.pending" type="button" class="console__chip-quote" :aria-label="CONSOLE.quoteLine(c.name)" @click="quoteLine(c)">{{ CONSOLE.quote }}</button>
              <button type="button" class="console__chip-x" :aria-label="CONSOLE.removeLine(c.name)" @click="dropLine(c.id)">×</button>
            </span>
            <span v-for="c in chapterLines" :key="'ch-' + c.id" class="console__chip console__chip--readonly" :style="c.vars" :title="CONSOLE.chapterLineTip">
              <span class="console__chip-tag" aria-hidden="true"></span>
              <span class="serif" :title="c.name">{{ c.name }}</span><span v-if="c.act" class="console__chip-act">· {{ c.act }}</span>
              <span class="console__chip-act">{{ c.from }}</span>
            </span>
            <span v-if="!chaptersReady && !chips.length && !candidates.length" class="console__none">{{ CONSOLE.chaptersLoading }}</span>
            <span v-else-if="!chips.length && !chapterLines.length && !candidates.length" class="console__none">{{ kind === 'card' ? CONSOLE.noLineYet : CONSOLE.noLineVolume }}</span>
            <button type="button" class="console__add" @click="$emit('open-lines')">{{ text.addLine }}</button>
          </div>
          <PendingItems v-if="candidates.length" :novel-id="novelId" :items="candidates" :kinds="LINES.chapterPending.kinds" compact @done="candidatesDone" />
        </template>

        <div v-else-if="open === 'people'" class="console__people">
          <button v-for="p in chosen" :key="p.id" type="button" class="console__person console__person--on" aria-pressed="true" :title="CONSOLE.dropPersonTip(p.name)" @click="dropPerson(p.id)"><span class="console__person-name">{{ p.name }}</span></button>
          <span v-if="!chosen.length" class="console__none">{{ CONSOLE.noPeopleYet }}</span>
          <button type="button" class="console__add" data-ppick-trigger :aria-expanded="pickerOpen" @click="pickerOpen = !pickerOpen">{{ CONSOLE.addPerson }}</button>
        </div>

        <template v-else-if="open === 'questions'">
          <div v-for="r in pending" :key="r.index" class="console__q">
            <span class="console__q-text">{{ r.q }}</span>
            <form class="console__q-row" @submit.prevent="answer(r)">
              <input v-model="drafts[r.index]" type="text" class="console__q-input" :aria-label="CONSOLE.answerAria(r.q)" :placeholder="CONSOLE.answerHolder">
              <button type="submit" class="console__q-ok">{{ CONSOLE.answerOk }}</button>
            </form>
          </div>
          <span v-if="!pending.length && !answered.length" class="console__none">{{ CONSOLE.noQuestions }}</span>
          <template v-if="answered.length">
            <span class="block__label">{{ CONSOLE.answered }}</span>
            <div v-for="r in answered" :key="r.index" class="console__done-row">
              <div class="console__done-text"><span class="console__q-old">{{ r.q }}</span><span class="serif console__a">{{ r.a }}</span></div>
              <button type="button" class="soft-btn console__redo" :aria-label="CONSOLE.reopenAria(r.q)" @click="reopen(r)">{{ CONSOLE.reopen }}</button>
            </div>
          </template>
        </template>

        <template v-else-if="open === 'seeds'">
          <div v-for="s in seedList" :key="s.id" class="console__seed">
            <span class="serif console__seed-what" :title="s.what">{{ s.what }}</span>
            <span class="console__seed-at" :title="CONSOLE.seedAt(s.chapter_label)">{{ CONSOLE.seedAt(s.chapter_label) }}</span>
            <span class="console__seed-tag" :class="{ 'console__seed-tag--ai': s.close_here }">{{ s.close_here ? CONSOLE.seedAi : CONSOLE.seedNotHere }}</span>
          </div>
          <span v-if="!seedList.length" class="console__none">{{ CONSOLE.seedsNone }}</span>
          <p class="console__seeds-note">{{ CONSOLE.seedsNote }}</p>
        </template>

        <template v-else-if="open === 'plan'">
          <p v-if="staleReasons.length" class="console__stale" role="status">{{ staleReasons.join("") }}<button v-if="canReplan" type="button" class="soft-btn console__stale-go" @click="$emit('replan')">{{ CONSOLE.planStaleGo }}</button></p>
          <span class="block__label">{{ CONSOLE.planShifts }}</span>
          <span v-for="s in shifts" :key="s.id" class="console__plan-line">{{ s.text }}</span>
          <span v-if="!shifts.length" class="console__none">{{ CONSOLE.planNone }}</span>
          <span class="block__label">{{ CONSOLE.planResources }}</span>
          <span v-for="r in resourceLines" :key="r.id" class="console__plan-line">{{ r.text }}</span>
          <span v-if="!resourceLines.length" class="console__none">{{ CONSOLE.planNone }}</span>
          <span class="block__label">{{ CONSOLE.planStory }}</span>
          <p v-if="story" class="serif console__story">{{ story }}</p>
          <span v-else class="console__none">{{ CONSOLE.planStoryNone }}</span>
        </template>

        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      </div>
      <PersonPicker v-if="open === 'people' && pickerOpen" :people="peopleList" :selected="chosen.map((p) => p.id)" :planned="plannedPeople" @add="addPerson" @close="pickerOpen = false" />
    </section>`,
};
