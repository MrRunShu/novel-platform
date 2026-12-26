import { computed, ref, watch } from "vue";
import { PageHeader, StateBlock, refOf } from "../ui/index.js";
import LineList from "./LineList.js";
import LineView from "./LineView.js";
import SeedList from "./SeedList.js";
import { PAGE } from "./labels.js";
import { lineSections, lineViews } from "./model.js";

// 看的是哪里：tab 哪个标签；lineId 打开的那条线（空＝列表）；stepId 图上选中的那一步
export const emptyView = () => ({ tab: "lines", lineId: "", stepId: "" });

// 线库的内容区：页头、「故事线」「伏笔」两个标签、列表、一条线自己的画面。放进 TwoPane 的 main 插槽里，不含聊天栏。
// 数据的形状见 model.js 和 layout.js。去别的页都发 go，带引用：card:id｜step:id｜read:章 id。改内容一律走 perform(动作) => Promise：抛错就把原因写在操作的旁边，打的字留着。
// flashId：亮一下的那一行（线、待确认的线、伏笔的 id），聊天里点「查看 ›」时由外面给；组件自己滚到它。
export default {
  components: { LineList, LineView, PageHeader, SeedList, StateBlock },
  props: {
    bookName: { type: String, default: "" },
    view: { type: Object, required: true },
    lines: { type: Array, default: () => [] },
    pending: { type: Array, default: () => [] }, // 待确认的新线，和留着以后用的候选（state 是 candidate）：[{ id, name, intro, source, state }]，source 例：来源：第 17 章的审核问题
    seeds: { type: Array, default: () => [] }, // 埋设那一章没写的不要给
    cards: { type: Array, default: () => [] }, // [{ id, name, premise, chapters: [起, 止] | null }]，按先后
    progress: { type: Object, default: () => ({ last: 0, ranges: [] }) },
    flashId: { type: String, default: "" },
    query: { type: String, default: "" }, // 一打开就搜这个（例：只看谁的线）
    loading: Boolean,
    error: { type: String, default: "" },
    closable: Boolean,
    perform: { type: Function, required: true },
  },
  emits: ["update:view", "close", "retry", "go"],
  setup(props, { emit }) {
    // 列表的筛选放在这里：从一条线退回列表时还在，「上一条、下一条」也按它走
    const filter = ref({ query: "", closed: false, oldestFirst: false });
    watch(() => props.query, (query) => query && (filter.value = { ...filter.value, query }), { immediate: true });
    const flash = ref(props.flashId);
    watch(() => props.flashId, (id) => (flash.value = id));

    const views = computed(() => lineViews(props.lines, props.progress));
    const sections = computed(() => lineSections(views.value, filter.value));
    const current = computed(() => views.value.find((v) => v.id === props.view.lineId) || null);
    const closedCount = computed(() => props.lines.filter((l) => l.closed).length);
    const closedSeeds = computed(() => props.seeds.filter((s) => s.closed).length);
    // 当前这条不在筛选结果里（刚标了完结）时，按它自己那一类排
    const siblings = computed(() => {
      const all = sections.value.flatMap((s) => s.lines);
      if (!current.value || all.some((l) => l.id === current.value.id)) return all;
      return lineSections(views.value, { closed: current.value.closed, oldestFirst: filter.value.oldestFirst })[0].lines;
    });

    const go = (patch) => emit("update:view", { ...props.view, ...patch });
    const openLine = (id) => go({ tab: "lines", lineId: id, stepId: "" });
    const showInList = (id) => {
      const line = props.lines.find((l) => l.id === id);
      filter.value = { ...filter.value, query: "", closed: !!line?.closed };
      flash.value = id;
      go({ tab: "lines", lineId: "", stepId: "" });
    };
    // 合并、删除做完时，那条线的画面已经跟着数据没了，去哪里要由这一层定
    const performHere = async (action) => {
      const result = await props.perform(action);
      if (action.type === "line-merge") openLine(action.into_id);
      if (action.type === "line-delete") go({ lineId: "", stepId: "" });
      return result;
    };
    const showSeed = (id) => {
      flash.value = id;
      go({ tab: "seeds" });
    };
    // 外面点名要看的那一行，先保证它在当前的筛选里
    watch(() => [props.flashId, props.loading], ([id]) => {
      const line = props.lines.find((l) => l.id === id);
      if (line) filter.value = { ...filter.value, query: "", closed: !!line.closed };
    }, { immediate: true });
    return { filter, flash, views, sections, current, closedCount, closedSeeds, siblings, go, openLine, performHere, showInList, showSeed, refOf, PAGE };
  },
  template: `
    <div class="lp">
      <PageHeader :crumb="bookName" :title="PAGE.title" :closable="closable" :close-label="PAGE.collapse" @close="$emit('close')" />
      <div class="lp-tabs">
        <div class="lp-tabs__list" role="tablist" :aria-label="PAGE.tabs">
          <button v-for="t in ['lines', 'seeds']" :key="t" type="button" role="tab" class="lp-tab" :class="{ 'lp-tab--on': view.tab === t }" :aria-selected="view.tab === t"
                  @click="go({ tab: t, ...(t === 'lines' && { lineId: '', stepId: '' }) })">{{ PAGE[t] }}<span class="lp-tab__n ui-num">{{ $props[t].length }}</span></button>
        </div>
        <span class="ui-sp"></span>
        <template v-if="!loading && !error">
          <span v-if="view.tab === 'lines'" class="lp-sum"><b>{{ PAGE.openLines(lines.length - closedCount) }}</b><span>{{ PAGE.closedLines(closedCount) }}</span></span>
          <span v-else class="lp-sum"><b>{{ PAGE.openSeeds(seeds.length - closedSeeds) }}</b><span>{{ PAGE.closedSeeds(closedSeeds) }}</span></span>
          <button v-if="view.tab === 'lines' && pending.length" type="button" class="ui-lk ui-lk--s lp-pendlink" @click="showInList(pending[0].id)"><i aria-hidden="true"></i>{{ PAGE.pending(pending.length) }}</button>
        </template>
      </div>
      <section class="ui-card lp-body" data-land>
        <StateBlock v-if="error" kind="error" class="lp-state" :text="error" @retry="$emit('retry')" />
        <StateBlock v-else-if="loading" kind="loading" class="lp-state" />
        <SeedList v-else-if="view.tab === 'seeds'" :seeds="seeds" :lines="lines" :cards="cards" :progress="progress" :flash-id="flash" :perform="perform"
                  @line="openLine" @chapter="$emit('go', refOf('read', $event))" />
        <LineView v-else-if="current" :key="current.id" :line="current" :lines="views" :siblings="siblings" :seeds="seeds" :cards="cards" :progress="progress" :step-id="view.stepId" :perform="performHere"
                  @update:step-id="go({ stepId: $event })" @back="showInList(current.id)" @line="openLine"
                  @seeds="go({ tab: 'seeds' })" @seed="showSeed" @go="$emit('go', $event)" />
        <LineList v-else v-model:filter="filter" :sections="sections" :lines="lines" :pending="pending" :cards="cards" :flash-id="flash" :perform="perform" @open="openLine" @created="showInList" />
      </section>
    </div>`,
};
