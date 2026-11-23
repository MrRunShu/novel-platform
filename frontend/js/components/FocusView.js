import { computed, nextTick, onMounted, ref, watch } from "vue";
import { api, errorText } from "../api.js";
import { CHAPTER_STATUS, MAX_CHAPTERS, chapterTally, checkTally, nextToWrite } from "../chapterInfo.js";
import { LABELS } from "../labels.js";
import { latestOnly } from "../latest.js";
import ErrorNotice from "./ErrorNotice.js";
import { AnnoEntry, AnnoPop } from "./Annotation.js";
import EditableText from "./EditableText.js";
import { isOpen } from "../annotations.js";
import FocusChapter from "./FocusChapter.js";
import FocusFooter from "./FocusFooter.js";
import FocusShifts from "./FocusShifts.js";
import PlanEmpty from "./PlanEmpty.js";

// 故事卡的聚焦模式：把这张卡的章表摊开，每个文字格都能直接改。
// 页顶面板是终点、人物状态变化、检测汇总和程序算出的警告；中间一行转折点分布；然后每章一行（节点、竖线、章卡、章末）；
// 底下是"＋ 加一章"、转折点列表和页脚。
// 终点只存卡上一处：面板里改的和最后一章的"终点"带是同一个值。
// 终点、转折点、人物状态自己取（GET plan）；章的数据由上层给（chapters），因为章页和目录也在用。
// 任何一处改完：先让上层重新取章（refresh），再重取 plan，警告随之刷新。正在写章（busy）时结构不能改，后端也拒绝。
// 加章、删章、写这一章牵涉确认框和写章状态，交给上层（emit）。
// target 是从卡页点进来要定位的那一章：滚到它并短暂高亮。进入聚焦页就算作者看过了"✦ AI 刚改"，通知后端清掉。
const L = LABELS.focus;

export default {
  components: { AnnoEntry, AnnoPop, EditableText, ErrorNotice, FocusChapter, FocusFooter, FocusShifts, PlanEmpty },
  props: {
    novelId: { type: String, required: true },
    base: { type: String, required: true }, // 这张卡的接口路径
    card: { type: Object, required: true }, // GET 卡
    chapters: { type: Array, required: true }, // GET chapters：含待写章，每项有 status 和计划字段
    chapterTo: { type: Function, required: true }, // (章 id) => 章页的路由
    busy: Boolean, // 正在写章
    refresh: { type: Function, required: true }, // () => Promise：上层重新取章
    actions: { type: Object, required: true }, // 采纳、拒绝（和聊天里的建议卡同一套）
    markDone: { type: Function, required: true },
    target: { type: String, default: "" },
  },
  emits: ["exit", "write", "add", "delete"],
  setup(props, { emit }) {
    const plan = ref(null); // {endpoint, shifts, warnings}
    const people = ref({});
    const error = ref("");
    const hit = ref(""); // 正在高亮的章 id

    const beginLoad = latestOnly();
    async function loadPlan() {
      const isLatest = beginLoad();
      try {
        const p = await api("GET", `${props.base}/plan`);
        if (isLatest()) [plan.value, error.value] = [p, ""];
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    // 人物状态变化只存人物 id，名字从设定里取；取不到不影响别的
    async function loadPeople() {
      try {
        const docs = await api("GET", `/novels/${encodeURIComponent(props.novelId)}/docs`);
        people.value = Object.fromEntries(docs.flatMap((d) => d.people ?? []).map((p) => [p.id, p.name]));
      } catch {
        people.value = {};
      }
    }
    // 看过了：后端清掉这张卡和各章的"✦ AI 刚改"。这一次进来的页面上标记还在（章表已经取到），下次取章才没有；失败不打扰
    const seen = () => api("POST", `${props.base}/seen?focus=true`).catch(() => {});
    onMounted(() => Promise.all([loadPlan(), loadPeople(), seen()]));
    watch(() => props.chapters, loadPlan); // 章在别处变了（删章、聊天里改了）

    // 定位：目标章和 plan 都到齐后滚过去一次
    let located = "";
    watch(
      [() => props.target, () => props.chapters.length, plan],
      async ([target]) => {
        if (!target || located === target || !plan.value || !props.chapters.some((c) => c.id === target)) return;
        located = target;
        await nextTick();
        document.getElementById(`fchap-${target}`)?.scrollIntoView({ block: "center" });
        hit.value = target;
        setTimeout(() => (hit.value = ""), 2200);
      },
      { immediate: true },
    );

    // 改完先让上层的章刷新，再取 plan：文字格保存成功后马上显示新值，不闪回旧的
    async function mutate(request) {
      await request();
      await Promise.all([props.refresh(), loadPlan()]);
    }
    const url = (tail) => `${props.base}/${tail}`;
    const saveEndpoint = (text) => mutate(() => api("PUT", url("endpoint"), { text }));
    const savePlan = (chapterId) => (fields) => mutate(() => api("PUT", url(`chapters/${encodeURIComponent(chapterId)}/plan`), fields));
    const saveShift = (id, fields) => mutate(() => api("PUT", url(`shifts/${encodeURIComponent(id)}`), fields));
    const removeShift = (id) => mutate(() => api("DELETE", url(`shifts/${encodeURIComponent(id)}`)));
    const addShift = () => mutate(() => api("POST", url("shifts"), { kind: "plot", content: "", chapter_id: props.chapters[0]?.id ?? null }));

    const written = computed(() => chapterTally(props.chapters).done);
    const next = computed(() => nextToWrite(props.chapters));
    // 下一个要写的是待写章才给"写这一章"；它前面还有写到一半的章时，那一章要先从它自己的页面接着写
    const writable = (c) => c.status === CHAPTER_STATUS.PLANNED && next.value?.id === c.id;
    const canAdd = computed(() => props.chapters.length < MAX_CHAPTERS);
    const canReplan = computed(() => props.chapters.length > 0 && props.chapters.every((c) => c.status === CHAPTER_STATUS.PLANNED));
    const chapterList = computed(() => props.chapters.map((c) => ({ id: c.id, position: c.position })));
    const pendingNew = computed(() => props.card.pending === "new");

    // 检测行：写完的章里几章达成、几章偏离，另有"可能越界"的条数；没有写完的章（或一条结果都没有）就不显示
    const tally = computed(() => checkTally(props.chapters));

    // 转折点：每章一行里的徽标和节点大小、分布条都由它来
    const plots = computed(() => (plan.value?.shifts ?? []).filter((s) => s.kind === "plot"));
    const turningsOf = (chapterId) => plots.value.filter((s) => s.chapter_id === chapterId);
    // 分布条：每章一个点，实心 = 有转折点，空心绿 = 只有铺垫，灰 = 没有；有转折点的点旁标"第 N 章"，铺垫再加"· 铺垫"
    const pace = computed(() =>
      props.chapters.map((c) => {
        const here = turningsOf(c.id);
        const state = here.some((s) => !s.tag) ? "on" : here.length ? "set" : "off";
        const label = here.length ? L.chapterNo(c.position) + (state === "set" ? ` · ${L.setup}` : "") : String(c.position);
        return { id: c.id, state, label };
      }),
    );
    const onWrite = (chapterId) => emit("write", chapterId);

    // 批注：聊天对话是这张卡的；"终点＋人物状态变化"这一块是同一个批注目标
    const scope = computed(() => `card:${props.card.id}`);
    const annoHead = computed(() => ({ noteId: "head", label: LABELS.anno.where.head, target: { kind: "head" }, scope: scope.value }));

    return {
      L, plan, people, error, hit, loadPlan, saveEndpoint, savePlan, saveShift, removeShift, addShift, written, next, writable, canAdd, canReplan, chapterList, tally, pace, pendingNew,
      turningsOf, onWrite, scope, annoHead, isOpen, hint: LABELS.anno.hint,
    };
  },
  template: `
    <div class="focus">
      <header class="focus__head">
        <div class="focus__titles">
          <span class="doc-head__kicker">故事卡 · {{ card.title }}</span>
          <h2 class="focus__title">{{ L.title }}</h2>
        </div>
        <span class="focus__sum">共 {{ chapters.length }} 章 · 已写 {{ written }} 章</span>
        <button type="button" class="soft-btn soft-btn--bold" @click="$emit('exit')">{{ L.exit }}</button>
      </header>

      <ErrorNotice v-if="error" :text="error" :on-retry="loadPlan" />

      <template v-if="plan">
        <p class="pl-hint">{{ hint }}</p>
        <section class="pl-head" :class="{ 'pl-sel': isOpen('head') }" aria-label="这张卡的终点和检测">
          <span class="pl-k">{{ L.endpoint }}<span v-if="card.ai_touched" class="pl-aitag">{{ L.aiTouched }}</span><AnnoEntry :a="annoHead" :disabled="busy" /></span>
          <EditableText :value="plan.endpoint" label="这张卡的终点" placeholder="这张卡最后停在哪里？点这里写" :readonly="busy" :save="saveEndpoint" />
          <span class="pl-k">{{ L.people }}</span>
          <FocusShifts kind="person" :shifts="plan.shifts" :chapters="chapterList" :people="people" :disabled="busy" :save="saveShift" :remove="removeShift" />
          <template v-if="tally">
            <span class="pl-k">{{ L.check }}</span>
            <span class="pl-v pl-tally">{{ tally }}</span>
          </template>
          <template v-if="plan.warnings.length">
            <span class="pl-k">提示</span>
            <ul class="focus__warns"><li v-for="w in plan.warnings" :key="w">⚠ {{ w }}</li></ul>
          </template>
        </section>
        <AnnoPop :a="annoHead" />

        <div class="pl-pace" :aria-label="L.paceLabel">
          <span class="pl-pl">{{ L.paceLabel }}</span>
          <span v-for="(p, i) in pace" :key="p.id" class="pl-pt">
            <span v-if="i" class="pl-ln"></span><span class="pl-dot" :class="p.state === 'off' ? '' : p.state"></span><span class="pl-cn">{{ p.label }}</span>
          </span>
        </div>
      </template>

      <PlanEmpty v-if="!chapters.length" :base="base" :can-plan="!busy" @done="refresh" />

      <FocusChapter v-for="(c, i) in chapters" :key="c.id" :chapter="c" :base="base" :to="chapterTo(c.id)" :disabled="busy" :can-write="writable(c)"
                    :is-last="i === chapters.length - 1" :endpoint="plan?.endpoint ?? card.endpoint" :pending="pendingNew" :turnings="turningsOf(c.id)"
                    :highlight="hit === c.id" :scope="scope" :delay="0.1 + i * 0.35"
                    :save-plan="savePlan(c.id)" :save-endpoint="saveEndpoint" @write="onWrite(c.id)" @delete="$emit('delete', c)" />

      <button v-if="canAdd" type="button" class="items__add lit focus__add" :disabled="busy" @click="$emit('add')">＋ 加一章</button>
      <PlanEmpty v-if="canReplan" replan :base="base" :can-plan="!busy" @done="refresh" />

      <section v-if="plan" class="focus__shifts" aria-label="转折点">
        <h3 class="focus__sub">{{ L.turning }}</h3>
        <FocusShifts kind="plot" :shifts="plan.shifts" :chapters="chapterList" :disabled="busy" :save="saveShift" :remove="removeShift" :add="chapters.length ? addShift : undefined" />
      </section>

      <FocusFooter :card="card" :chapters="chapters" :next="next" :busy="busy" :actions="actions" :mark-done="markDone" @write="onWrite" />
    </div>`,
};
