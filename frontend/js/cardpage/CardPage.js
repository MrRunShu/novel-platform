import { computed, nextTick, onMounted, ref, watch } from "vue";
import StageRoute from "../route/StageRoute.js";
import { storyOf } from "../route/stageStory.js";
import { StateBlock, hasDrafts } from "../ui/index.js";
import { landOn } from "../ui/land.js";
import CardHeader from "./CardHeader.js";
import CardOutline from "./CardOutline.js";
import ChapterList from "./ChapterList.js";
import ChapterPane from "./ChapterPane.js";
import InboxPanel from "./InboxPanel.js";
import PeoplePanel from "./PeoplePanel.js";
import { HEAD, LOWER } from "./labels.js";
import { ALL } from "./reviewModel.js";

// 页面正在看什么。外面存着（聊天里的「查看 ›」、换卡都要改它），用 v-model:view 传进来。
export const emptyView = () => ({
  tab: "chapters", // 下半块看哪一样：chapters 章节｜inbox 审核｜people 人物与伏笔
  chapterId: null, // 正开着哪一章的正文；空 = 看清单，null = 刚打开、还没选过
  size: "big", // 路线图平时多大：big｜low｜off
  readSize: "low", // 开着正文时多大：自动压矮，他改过的另记
  look: null, // 从别处点名要看图上的哪一样：{ type: "stage"｜"step"｜"chapter", id }。每次给一个新的，图就走过去
  filter: "all", // 审核页签只看哪一类
  stage: "", // 审核页签看哪个阶段：阶段 id｜"*" 全部；空 = 没点过，自己挑一个
  review: "", // 从别处点名要看的那一次审核
  para: null, // 开着的那一章翻到第几段：{ index, quiet 他正看着改过的一处就不翻 }。每次给一个新的
});

// 故事卡页的中间内容区：页头 → 卡纲 → 剧情路线图 → 下半块（章节、审核、人物与伏笔三个页签；点一章，章节那一页就地变成正文，图压矮）。
// 只管长相和交互，不取数、不发请求：
//   数据全从 props 进来；
//   会改到书的都调 perform(动作) => Promise：等新数据从 props 传进来才算完；失败就 reject，原因写在按下的地方，打的字还在；
//   去看某样东西发 go 事件，带引用；不会失败的意图发 act 事件，带 { type, … }：new-card remove-card promote-ask revise discuss discuss-item need-people reload-chapter reload-people reload-reviews；
//   「正在看什么」是 v-model:view。还有没有没存的字：ui/drafts.js 的 hasDrafts()。
export default {
  components: { CardHeader, CardOutline, ChapterList, ChapterPane, InboxPanel, PeoplePanel, StageRoute, StateBlock },
  props: {
    card: { type: Object, default: null }, // { id, name, label, bookName, premise, scenes: [{ text, used }], prevId, nextId, canPromote, finished, firstNo 头一章在全书是第几章 }
    cards: { type: Array, default: () => [] }, // 页头菜单里的故事卡：[{ id, name }]
    route: { type: Object, default: null }, // GET /cards/{卡}/route 的回复，原样给
    lines: { type: Array, default: () => [] }, // 全书的故事线，见 StageRoute
    draft: { type: Object, default: null }, // 右边正摆着的草稿 { kind, name }，见 StageRoute
    writing: { type: String, default: "" }, // 正在写哪一章（章 id）
    busy: Boolean, // AI 正在这张卡上干活（写章、起草、改正文……）
    doing: { type: String, default: "" }, // 干的是什么（写第 16 章），没有是空的
    revising: { type: Array, default: () => [] }, // AI 正在照哪几条意见改，见 reviewModel.js 的 settledOf
    places: { type: Array, default: () => [] }, // 正在改正文的哪几段、各改到哪了 [{ chapter_id, index, state }]
    broken: { type: String, default: "" }, // 上一章是怎么断的
    inbox: { type: Array, default: () => [] }, // 待处理，见 InboxPanel
    todoCount: { type: Number, default: 0 }, // 等他定几件：和侧栏上是同一个数
    reviews: { type: Object, default: null }, // 审过的每一次，见 InboxPanel；多一格 stale：data 是上次打开时留下的，这次还没读到新的
    chapterDetail: { type: Object, default: null }, // 正在看的那一章单独取的内容，见 ChapterPane
    people: { type: Object, default: null }, // 「人物与伏笔」要的 { world, seeds, error }：点开那一页（need-people）才去读
    view: { type: Object, default: emptyView },
    loading: Boolean,
    error: { type: String, default: "" },
    closable: Boolean, // 聊天栏开着：页头有「×」能收起内容区
    perform: { type: Function, required: true },
  },
  emits: ["update:view", "go", "act", "close", "retry"],
  setup(props, { emit }) {
    const root = ref(null);
    const map = ref(null);
    // 一下子改两样时，第二次要接着第一次的，不能等外面传回来
    let looking = props.view;
    watch(() => props.view, (now) => (looking = now), { flush: "sync" });
    const go = (patch) => emit("update:view", (looking = { ...looking, ...patch }));
    const act = (type, more = {}) => emit("act", { type, ...more });

    const story = computed(() => storyOf(props.route, { writing: props.writing, finished: props.card.finished, draft: props.draft, firstNo: props.card.firstNo }));
    const written = computed(() => story.value.chapters.filter((c) => c.state === "done"));
    const chapter = computed(() => story.value.chapters.find((c) => c.id === props.view.chapterId) || null);
    const own = computed(() => new Map(props.route.chapters.map((c) => [c.id, c])));
    const stale = computed(() => new Set(props.route.chapters.filter((c) => c.out_of_date && c.status === "done").map((c) => c.id)));
    const size = computed({ get: () => (chapter.value ? props.view.readSize : props.view.size), set: (now) => go(chapter.value ? { readSize: now } : { size: now }) });
    const tabs = computed(() => [
      { key: "chapters", n: written.value.length },
      { key: "inbox", n: props.todoCount, badge: true },
      { key: "people", n: 0 },
    ]);
    const onMap = ref(""); // 图上点着哪一章
    const lastRead = ref(""); // 刚看过哪一章：回到清单停在它那里
    const read = (id) => go({ tab: "chapters", chapterId: id, readSize: "low", para: null });
    function back() {
      lastRead.value = props.view.chapterId;
      go({ chapterId: "" });
    }
    watch(() => props.view.tab, (tab) => tab === "people" && act("need-people"), { immediate: true });
    // 点页签是自己挑一个阶段看；页头的「等你定 N 件」说的是全部
    const toTab = (tab) => go(tab === "inbox" ? { tab, stage: "", review: "" } : { tab });
    const toTodo = () => go({ tab: "inbox", chapterId: "", filter: "all", stage: ALL, review: "" });
    watch(() => props.card?.id, () => (lastRead.value = ""));

    // 开始写一章：没有正开着的字，就看着它写；前一章刚写完、他还停在那一章上，也跟过去
    const typing = () => hasDrafts("card:", "stage:", "chapter:") || !!root.value?.querySelector("textarea:focus, input:focus");
    if (props.writing && props.view.chapterId === null) read(props.writing); // 写到一半刷新：回到正在写的那一章
    watch(() => props.writing, (now, was) => now && !typing() && (!props.view.chapterId || props.view.chapterId === was) && read(now));

    // 从别处点名要看的
    async function look(to) {
      if (!to) return;
      await nextTick();
      map.value?.look(to);
    }
    watch(() => props.view.look, look);
    onMounted(() => look(props.view.look));

    const editCard = (field) => (value) => props.perform({ type: "edit-card", field, value });
    const stageActions = {
      save: (stageId, cells) => props.perform({ type: "edit-stage", stageId, cells }),
      swapTurn: (stageId, index) => props.perform({ type: "swap-turn", stageId, index }),
      askTurn: (stageId) => props.perform({ type: "ask-turn", stageId }),
      end: (stageId) => props.perform({ type: "end-stage", stageId }),
    };
    const suggestTurn = (stageId) => stageActions.askTurn(stageId).catch((e) => act("failed", { reason: e.message }));
    const next = () => props.perform({ type: "next" }).catch((e) => act("failed", { reason: e.message }));
    // 图上点了审过的记号、一条提议：翻到审核页签里那一次、那一条，聊天跟着摆出来
    const toReview = (id) => go({ tab: "inbox", chapterId: "", filter: "all", stage: "", review: id });
    async function toTip(id) {
      toReview(props.inbox.find((x) => x.id === id).review);
      act("discuss-item", { id });
      await nextTick();
      landOn(root.value.querySelector(`.cp-low [data-todo="${id}"]`));
    }
    const tips = computed(() => props.inbox.filter((x) => x.idea));
    const stopReview = (jobId) => props.perform({ type: "review-stop", jobId }).catch((e) => {
      act("failed", { reason: e.message });
      throw e;
    });
    const showPerson = (who) => (go({ size: "big" }), map.value.showPerson(who));
    return { root, map, story, written, chapter, own, stale, size, tabs, onMap, lastRead, go, toTab, toTodo, act, read, back, editCard, stageActions, suggestTurn, next, toReview, toTip, tips, stopReview, showPerson, HEAD, LOWER };
  },
  template: `
    <div ref="root" class="cp" :aria-label="HEAD.cards">
      <StateBlock v-if="error" class="ui-card cp__state" kind="error" :text="error" @retry="$emit('retry')" />
      <StateBlock v-else-if="loading || !card" class="ui-card cp__state" kind="loading" />
      <template v-else>
        <CardHeader :card="card" :cards="cards" :written="written.length" :started="story.stages.length > 0" :todo-count="todoCount" :rename="editCard('name')" :closable="closable"
                    @go="$emit('go', $event)" @new-card="act('new-card')" @remove-card="act('remove-card')" @close="$emit('close')" @todo="toTodo" />
        <CardOutline :key="card.id" :card="card" :save="editCard('premise')" :save-scenes="editCard('scenes')" @promote="act('promote-ask')" />
        <StageRoute :key="'map' + card.id" ref="map" v-model:size="size" class="cp-map" @pick="onMap = $event" :data-land="view.look?.type" :route="route" :premise="card.premise || ''" :lines="lines" :writing="writing" :reading="view.chapterId" :draft="draft" :finished="card.finished" :first-no="card.firstNo" :busy="busy" :stage-actions="stageActions"
                    @read="read" @next="next" @suggest-turn="suggestTurn" @revise="act('revise', $event)" @discuss="act('discuss', $event)"
                    :reviews="reviews?.stale ? null : reviews?.data" :tips="tips" :stop-review="stopReview" @review="toReview" @tip="toTip" />
        <section class="ui-card cp-low" data-land :aria-label="LOWER.label">
          <ChapterPane v-if="chapter" :chapter="chapter" :chapters="story.chapters" :story="own.get(chapter.id).story" :detail="chapterDetail" :broken="broken" :items="inbox" :places="places" :para="view.para" :busy="busy" :perform="perform"
                       @back="back" @open="read" @retry="act('reload-chapter')" />
          <template v-else>
            <div class="cp-tabs" role="tablist" :aria-label="LOWER.label">
              <button v-for="t in tabs" :key="t.key" type="button" role="tab" class="cp-tab" :aria-selected="view.tab === t.key" @click="toTab(t.key)">{{ LOWER.tabs[t.key] }}<span v-if="t.n" :class="t.badge ? 'cp-badge' : 'cp-tab__n'">{{ t.n }}</span></button>
              <span class="ui-sp"></span><span v-if="view.tab === 'chapters' && story.chapters.length" class="cp-sub">{{ LOWER.hint }}</span></div>
            <InboxPanel v-if="view.tab === 'inbox'" :key="'inbox' + card.id" :items="inbox" :count="todoCount" :reviews="reviews" :route="route" :stages="story.stages" :revising="revising" :doing="doing" :view="view" :perform="perform"
                        @update:view="go" @go="$emit('go', $event)" @discuss="act('discuss-item', { id: $event })" @retry="act('reload-reviews')" />
            <PeoplePanel v-else-if="view.tab === 'people'" :chapters="story.chapters" :world="people?.world" :seeds="people?.seeds" :error="people?.error" :perform="perform"
                         @person="showPerson" @chapter="map.locate($event)" @retry="act('reload-people')" />
            <ChapterList v-else :key="card.id" :story="story" :stale="stale" :at="lastRead" :marked="onMap || lastRead" :busy="busy" :perform="perform" @open="read" />
          </template>
        </section>
      </template>
    </div>`,
};
