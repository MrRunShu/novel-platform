import { computed, onMounted, reactive, ref, watch } from "vue";
import InPlaceText from "./InPlaceText.js";
import { api, errorText } from "../api.js";
import { CONSOLE } from "../labels.js";
import { lineVars } from "../lineColors.js";
import { refreshSuggestions, setQuote } from "../stores/chat.js";

// 卡纲、卷纲的控制台（画布 Write / Volume）：一个大字、一排胶囊、一块固定 200 高的详情区；卡和卷共用，
// 两者只在 KINDS 这张表和 labels.js 的 CONSOLE 上不同。一眼看到状态，每一项直接点、直接改，不做展开页；
// 双击控制台的空白处发出 open-text，由页面带去原来的文字页。
// 作者填的格子（想法、挂的线、人物、答案）都经 consoleUrl 保存，保存后发出 saved，页面重新取数据再把新值传回来。
const KINDS = {
  // linesField：线挂在哪一格；pack：把"挂着的线"变成那一格要的形状
  card: { linesField: "attached_lines", pack: (list) => list.map(({ line_id, kind }) => ({ line_id, kind })), people: true, plan: true },
  volume: { linesField: "line_ids", pack: (list) => list.map((l) => l.line_id), people: false, plan: false },
};

export default {
  components: { InPlaceText },
  props: {
    novelId: { type: String, required: true },
    kind: { type: String, required: true }, // card | volume
    title: { type: String, required: true }, // 引用时带给聊天的名字
    target: { type: String, required: true }, // 引用时的 ref
    accent: { type: String, default: "camel" },
    consoleUrl: { type: String, required: true }, // PUT 想法、线、人物、答案的接口
    planUrl: { type: String, default: "" }, // 卡的计划接口（"AI 的规划"用）
    big: { type: String, default: "" }, // 大字：卡的核心、卷的基调
    endpoint: { type: String, default: null }, // 终点；不是 null 才显示（只有卡有）
    idea: { type: String, default: "" },
    lines: { type: Array, default: () => [] }, // 挂着的线：卡是 [{line_id, kind}]，卷是线 id
    people: { type: Array, default: () => [] }, // 对应的人物 id（只有卡）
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
        if (cfg.people) peopleList.value = (await api("GET", `${base}/docs`)).flatMap((d) => d.people ?? []);
      } catch (e) {
        error.value = errorText(e);
      }
    }
    onMounted(loadNames);
    // 挂了刚建的线、世界观里新加了人，名字表要跟上
    watch(() => [props.lines, props.people], () => {
      const known = new Set(lineList.value.map((l) => l.id));
      const knownPeople = new Set(peopleList.value.map((p) => p.id));
      if (attached.value.some((a) => !known.has(a.line_id)) || props.people.some((id) => !knownPeople.has(id))) loadNames();
    });

    const attached = computed(() => props.lines.map((l) => (typeof l === "string" ? { line_id: l, kind: "" } : l)));
    const chips = computed(() =>
      attached.value.flatMap((a) => {
        const line = lineList.value.find((l) => l.id === a.line_id);
        return line ? [{ id: a.line_id, name: line.name, act: a.kind, vars: lineVars(line.serial) }] : [];
      }),
    );
    const pickable = computed(() => peopleList.value.map((p) => ({ id: p.id, name: p.name, on: props.people.includes(p.id) })));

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
    const togglePerson = (id) => put({ people: props.people.includes(id) ? props.people.filter((p) => p !== id) : [...props.people, id] });
    const quoteLine = (c) => setQuote({ ref: `line:${c.id}`, text: `线 · ${c.name}` });
    const quote = () => setQuote({ ref: props.target, text: `${props.title} · “${props.big || ""}”` });

    // ---- 我的想法：平时是渲染好的文字，点一下改，"完成"回去 ----
    const mineEditing = ref(false);
    const mineDraft = ref("");
    const mineInput = ref(null);
    function mineStart() {
      mineDraft.value = props.idea;
      mineEditing.value = true;
      setTimeout(() => mineInput.value?.focus());
    }
    async function mineDone() {
      if (mineDraft.value.trim() === props.idea || (await put({ idea: mineDraft.value.trim() }))) mineEditing.value = false;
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

    // ---- AI 的规划：人物状态变化来自这张卡的计划（每次点开重新取） ----
    const shifts = ref([]);
    const resourceLines = ref([]);
    const staleNames = ref([]); // 规划之后改过的设定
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
        resourceLines.value = plan.planned_resources.map((r, i) => ({ id: i, text: CONSOLE.resourceText(r.person, r.resource, r.kind, r.note, r.position) }));
      } catch (e) {
        error.value = errorText(e);
      }
    }
    watch(() => props.planKey, () => open.value === "plan" && loadPlan());
    function pick(id) {
      open.value = id;
      error.value = "";
      if (id === "plan") loadPlan();
    }

    const caps = computed(() =>
      text.caps.map((c) => {
        const count = { lines: chips.value.length, people: props.people.length, questions: pending.value.length }[c.id] ?? 0;
        return { ...c, count: count || "", warn: c.id === "questions", on: open.value === c.id };
      }),
    );
    const hint = computed(() => text.caps.find((c) => c.id === open.value).hint);

    return {
      CONSOLE, text, cfg, open, error, caps, hint, chips, pickable, pick, put, dropLine, togglePerson, quoteLine, quote,
      mineEditing, mineDraft, mineInput, mineStart, mineDone, drafts, pending, answered, reopen, answer, shifts, resourceLines, staleNames,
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
        <InPlaceText class="console__big" :value="big" :label="kind === 'card' ? CONSOLE.coreAria : CONSOLE.toneAria"
                     :placeholder="kind === 'card' ? CONSOLE.coreHolder : CONSOLE.toneHolder" :save="saveBig" />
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
        <span class="block__label console__hint">{{ hint }}</span>

        <template v-if="open === 'mine'">
          <button v-if="!mineEditing" type="button" class="console__mine serif" :class="{ 'console__mine--empty': !idea }" :aria-label="CONSOLE.mineEdit" :title="CONSOLE.mineTip" @click="mineStart">{{ idea || CONSOLE.mineEmpty[kind] }}</button>
          <template v-else>
            <textarea ref="mineInput" v-model="mineDraft" class="console__mine-edit" :aria-label="CONSOLE.mineAria" :placeholder="CONSOLE.mineHolder[kind]"></textarea>
            <button type="button" class="soft-btn console__done" @click="mineDone">{{ CONSOLE.done }}</button>
          </template>
        </template>

        <div v-else-if="open === 'lines'" class="console__chips">
          <span v-for="c in chips" :key="c.id" class="console__chip" :style="c.vars">
            <span class="console__chip-tag" aria-hidden="true"></span>
            <span class="serif">{{ c.name }}</span><span v-if="c.act" class="console__chip-act">· {{ c.act }}</span>
            <button type="button" class="console__chip-quote" :aria-label="CONSOLE.quoteLine(c.name)" @click="quoteLine(c)">{{ CONSOLE.quote }}</button>
            <button type="button" class="console__chip-x" :aria-label="CONSOLE.removeLine(c.name)" @click="dropLine(c.id)">×</button>
          </span>
          <span v-if="!chips.length" class="console__none">{{ kind === 'card' ? CONSOLE.noLineYet : CONSOLE.noLineVolume }}</span>
          <button type="button" class="console__add" @click="$emit('open-lines')">{{ text.addLine }}</button>
        </div>

        <div v-else-if="open === 'people'" class="console__people">
          <button v-for="p in pickable" :key="p.id" type="button" class="console__person" :class="{ 'console__person--on': p.on }" :aria-pressed="p.on" @click="togglePerson(p.id)">{{ p.name }}</button>
          <span v-if="!pickable.length" class="console__none">{{ CONSOLE.noPeopleDoc }}</span>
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

        <template v-else-if="open === 'plan'">
          <p v-if="staleNames.length" class="console__stale" role="status">{{ CONSOLE.planStale(staleNames) }}<button v-if="canReplan" type="button" class="soft-btn console__stale-go" @click="$emit('replan')">{{ CONSOLE.planStaleGo }}</button></p>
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
    </section>`,
};
