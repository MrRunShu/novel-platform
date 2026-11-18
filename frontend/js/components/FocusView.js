import { computed, onMounted, ref, watch } from "vue";
import { api, errorText } from "../api.js";
import { CHAPTER_STATUS, MAX_CHAPTERS, checkParts, nextToWrite } from "../chapterInfo.js";
import { latestOnly } from "../latest.js";
import ErrorNotice from "./ErrorNotice.js";
import EditableText from "./EditableText.js";
import FocusChapter from "./FocusChapter.js";
import FocusShifts from "./FocusShifts.js";

// 故事卡的聚焦模式：把这张卡的章表摊开，每个文字格都能直接改。
// 页顶面板是终点、人物状态变化、检测结果和程序算出的警告；中间一行转折点分布；然后每章一张卡；底下是转折点列表和"＋ 加一章"。
// 终点、转折点、人物状态自己取（GET plan）；章的数据由上层给（chapters），因为章页和目录也在用。
// 任何一处改完：先让上层重新取章（refresh），再重取 plan，警告随之刷新。正在写章（busy）时结构不能改，后端也拒绝。
// 加章、删章、写这一章牵涉确认框和写章状态，交给上层（emit）。
export default {
  components: { EditableText, ErrorNotice, FocusChapter, FocusShifts },
  props: {
    novelId: { type: String, required: true },
    base: { type: String, required: true }, // 这张卡的接口路径
    cardName: { type: String, default: "" },
    chapters: { type: Array, required: true }, // GET chapters：含待写章，每项有 status 和计划字段
    chapterTo: { type: Function, required: true }, // (章 id) => 章页的路由
    busy: Boolean, // 正在写章
    readonly: Boolean, // 卡已完成：不能再写章、加章
    refresh: { type: Function, required: true }, // () => Promise：上层重新取章
  },
  emits: ["exit", "write", "add", "delete"],
  setup(props) {
    const plan = ref(null); // {endpoint, shifts, warnings}
    const people = ref({});
    const error = ref("");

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
    onMounted(() => Promise.all([loadPlan(), loadPeople()]));
    watch(() => props.chapters, loadPlan); // 章在别处变了（删章、聊天里改了）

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

    const written = computed(() => props.chapters.filter((c) => c.status !== CHAPTER_STATUS.PLANNED).length);
    const next = computed(() => nextToWrite(props.chapters));
    // 下一个要写的是待写章才给"写这一章"；它前面还有写到一半的章时，那一章要先从它自己的页面接着写
    const writable = (c) => !props.readonly && c.status === CHAPTER_STATUS.PLANNED && next.value?.id === c.id;
    const canAdd = computed(() => !props.readonly && props.chapters.length < MAX_CHAPTERS);
    const chapterList = computed(() => props.chapters.map((c) => ({ id: c.id, position: c.position })));

    // 检测行：每个写完的章有结果就说一句
    const checkLines = computed(() =>
      props.chapters.flatMap((c) => {
        const parts = checkParts(c.check);
        return c.status === CHAPTER_STATUS.DONE && parts.length ? [`第 ${c.position} 章 ${parts.join('　')}`] : [];
      }),
    );
    const hasDone = computed(() => props.chapters.some((c) => c.status === CHAPTER_STATUS.DONE));

    // 转折点分布：每章一个圆点，实心 = 有转折点，空心绿 = 只有铺垫，灰 = 没有
    const pace = computed(() =>
      props.chapters.map((c) => {
        const here = (plan.value?.shifts ?? []).filter((s) => s.kind === "plot" && s.chapter_id === c.id);
        const state = here.some((s) => !s.tag) ? "on" : here.length ? "set" : "off";
        return { id: c.id, position: c.position, state, label: { on: "有转折点", set: "只有铺垫", off: "没有转折点" }[state] };
      }),
    );

    return {
      plan, people, error, loadPlan, saveEndpoint, savePlan, saveShift, removeShift, addShift, written, writable, canAdd, chapterList, checkLines, hasDone, pace,
    };
  },
  template: `
    <div class="focus">
      <header class="focus__head">
        <div class="focus__titles">
          <span class="doc-head__kicker">故事卡 · {{ cardName }}</span>
          <h2 class="focus__title">章节安排</h2>
        </div>
        <span class="focus__sum">共 {{ chapters.length }} 章 · 已写 {{ written }} 章</span>
        <button type="button" class="soft-btn soft-btn--bold" @click="$emit('exit')">退出聚焦模式</button>
      </header>

      <ErrorNotice v-if="error" :text="error" :on-retry="loadPlan" />

      <template v-if="plan">
        <section class="focus__panel" aria-label="这张卡的终点和检测">
          <span class="focus__k">终点</span>
          <EditableText :value="plan.endpoint" label="这张卡的终点" placeholder="这张卡最后停在哪里？点这里写" :readonly="busy" :save="saveEndpoint" />
          <span class="focus__k">人物状态变化</span>
          <FocusShifts kind="person" :shifts="plan.shifts" :chapters="chapterList" :people="people" :disabled="busy" :save="saveShift" :remove="removeShift" />
          <template v-if="hasDone">
            <span class="focus__k">检测</span>
            <ul class="focus__checks"><li v-for="l in checkLines" :key="l">{{ l }}</li><li v-if="!checkLines.length" class="focus__none">已写的章没有要提示的</li></ul>
          </template>
          <template v-if="plan.warnings.length">
            <span class="focus__k">提示</span>
            <ul class="focus__warns"><li v-for="w in plan.warnings" :key="w">⚠ {{ w }}</li></ul>
          </template>
        </section>

        <div class="focus__pace" aria-label="转折点分布">
          <span class="focus__pacelabel">转折点分布</span>
          <span v-for="p in pace" :key="p.id" class="focus__pt" :title="'第 ' + p.position + ' 章：' + p.label">
            <span class="focus__dot" :class="'focus__dot--' + p.state"></span><sup class="focus__no">{{ p.position }}</sup>
          </span>
        </div>
      </template>

      <FocusChapter v-for="c in chapters" :key="c.id" :chapter="c" :base="base" :to="chapterTo(c.id)" :disabled="busy" :can-write="writable(c)"
                    :save-plan="savePlan(c.id)" @write="$emit('write', c.id)" @delete="$emit('delete', c)" />

      <button v-if="canAdd" type="button" class="items__add lit focus__add" :disabled="busy" @click="$emit('add')">＋ 加一章</button>

      <section v-if="plan" class="focus__shifts" aria-label="转折点">
        <h3 class="focus__sub">转折点</h3>
        <FocusShifts kind="plot" :shifts="plan.shifts" :chapters="chapterList" :disabled="busy" :save="saveShift" :remove="removeShift" :add="chapters.length ? addShift : undefined" />
      </section>
    </div>`,
};
