import { computed, nextTick, reactive, ref, watch } from "vue";
import { COMMON, circled } from "../labels/base.js";
import RouteMap from "../route/RouteMap.js";
import { layoutRoute, stepNumber } from "../route/layout.js";
import { StateBlock, hasDrafts, refOf } from "../ui/index.js";
import CardHeader from "./CardHeader.js";
import CardOutline from "./CardOutline.js";
import ChapterList from "./ChapterList.js";
import ChapterPane from "./ChapterPane.js";
import InboxPanel from "./InboxPanel.js";
import InsertForm from "./InsertForm.js";
import NextBar from "./NextBar.js";
import RepushForm from "./RepushForm.js";
import StageCompose from "./StageCompose.js";
import StageDetail from "./StageDetail.js";
import StageDraft from "./StageDraft.js";
import StageStrip from "./StageStrip.js";
import StepForm from "./StepForm.js";
import { HEAD, STEP_FORM, STRIP } from "./labels.js";
import { chaptersOfStep, nextChapter, redoPlan, span, stageViews, todoCount } from "./model.js";
import { nextStep } from "./nextStep.js";

// 页面正在看什么。页面自己存着（聊天里的「查看 ›」、换卡都要改它），用 v-model:view 传进来。
export const emptyView = () => ({
  chapterId: "", // 在看哪一章；空 = 看整张卡
  tab: "text", // 看一章时：text 正文｜outline 章纲
  stageId: "", // 展开着哪张阶段卡；"new" = 正在加一张
  route: "off", // 剧情路线图：off｜mini｜open
  stepId: "", // 路线图上选中的那一步
  seek: 0, // 从别处点名要看这一步：变一次，图就挪过去、闪几下
  filter: "all", // 待处理的筛选
});

// 故事卡页的中间内容区。三种样子：看整张卡（卡纲、阶段卡、章和待处理）、摊开剧情路线图、看某一章；页头和底条「下一步」一直在。
// 只管长相和交互，不取数、不发请求：
//   数据全从 props 进来；
//   会改到书的都调 perform(动作) => Promise：等新数据从 props 传进来才算完；失败就 reject，原因写在按下的地方，打的字还在；
//   去看某样东西发 go 事件，带引用（step:s8、line:l1、entry:e1……）；
//   不会失败的意图发 act 事件，带 { type, … }：new-card promote-ask open-outline quote annotate push discuss reload-chapter；
//   「正在看什么」是 v-model:view。还有没有没存的字：ui/drafts.js 的 hasDrafts()。
export default {
  components: { CardHeader, CardOutline, ChapterList, ChapterPane, InboxPanel, InsertForm, NextBar, RepushForm, RouteMap, StageCompose, StageDetail, StageDraft, StageStrip, StateBlock, StepForm },
  props: {
    card: { type: Object, default: null }, // { id, name, bookName, premise, settings, prevId, nextId, canPromote, phase, origin }
    cards: { type: Array, default: () => [] }, // 页头列表里的故事卡：[{ id, name, phase }]
    stages: { type: Array, default: () => [] }, // 阶段卡，按顺序：[{ id, name, intro, leadIn, premise, estChapters, rewritten, needsCheck, by }]
    steps: { type: Array, default: () => [] }, // 步，按先后；形状同 RouteMap 的 steps，另有 outOfDate
    chapters: { type: Array, default: () => [] }, // [{ id, no, title, story, status, words, stepIds, outOfDate }]
    lines: { type: Array, default: () => [] }, // 同 RouteMap 的 lines
    run: { type: Object, default: null }, // AI 正在干的活：{ id, kind, state: running | waiting, n, of, phase, asks }，kind、phase 见 labels/base.js 的 jobText
    inbox: { type: Array, default: () => [] }, // 待处理，见 InboxPanel
    draft: { type: Object, default: null }, // 加一张阶段卡走到哪了，见 StageCompose、StageDraft
    chapterDetail: { type: Object, default: null }, // 正在看的那一章单独取的内容，见 ChapterPane
    notes: { type: Array, default: () => [] }, // 正在看的那一章上还没交给 AI 的意见，见 ChapterText
    settingOptions: { type: Array, default: () => [] }, // 卡纲「相关设定」能挑的世界观条目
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
    const outlineOpen = ref(false);
    // 路线图右侧开着的表单，一张卡一份，换卡、关上路线图都不丢：{ kind: "repush", stepId, choice, rejoinId } { kind: "insert", afterStepId } 或 { kind: "add" }
    const forms = reactive({});
    const form = computed({ get: () => forms[props.card.id] || null, set: (now) => (forms[props.card.id] = now) });
    // 一下子改两样时（点细路上的一步：摊开图、选中它），第二次要接着第一次的，不能等外面传回来
    let looking = props.view;
    watch(() => props.view, (now) => (looking = now), { flush: "sync" });
    const go = (patch) => emit("update:view", (looking = { ...looking, ...patch }));
    const act = (type, more = {}) => emit("act", { type, ...more });

    // 草稿还没采纳时也排进那一排和小图里（淡黄、虚线），步号接着往下数
    const drafting = computed(() => (props.draft?.state === "draft" ? props.draft.stages : []));
    const allStages = computed(() => [...props.stages, ...drafting.value.map((g) => ({ ...g, state: "draft" }))]);
    const allSteps = computed(() => [...props.steps, ...drafting.value.flatMap((g) => g.steps.map((s) => ({ ...s, stageId: g.id, unconfirmed: true })))]);
    const stepNumbers = computed(() => new Map(allSteps.value.map((s, i) => [s.id, stepNumber(allSteps.value, i)])));
    const views = computed(() => stageViews(props.stages, props.steps, props.chapters));
    const stripViews = computed(() => (drafting.value.length ? stageViews(allStages.value, allSteps.value, props.chapters) : views.value));
    const layout = computed(() => layoutRoute(allSteps.value.map((s) => ({ ...s, altCount: s.pending ? 0 : (s.options || []).length }))));
    // 路线图的步面板要写「对应第 14–15 章」
    const routeSteps = computed(() =>
      props.steps.map((s) => {
        const at = span(chaptersOfStep(s.id, props.chapters).map((c) => c.no));
        return at ? { ...s, chapters: COMMON.chapters(at.from, at.to) } : s;
      }),
    );
    const zones = computed(() => views.value.map((v) => ({ id: v.stage.id, no: v.label, name: v.stage.name, premise: v.stage.premise || "", rewritePending: (v.stage.rewritten || []).length > 0 })));

    const chapter = computed(() => props.chapters.find((c) => c.id === props.view.chapterId) || null);
    const todo = computed(() => todoCount(props.inbox));
    const progress = computed(() => {
      if (props.chapters.length) return HEAD.written(props.chapters.filter((c) => c.status === "done").length, props.chapters.length);
      return props.steps.length ? HEAD.unplanned(props.steps.length) : COMMON.nothing;
    });
    const plan = computed(() => nextStep({ card: props.card, stages: props.stages, steps: props.steps, chapters: props.chapters, run: props.run, todoCount: todo.value, viewing: chapter.value }));
    const now = computed(() => {
      const next = nextChapter(props.chapters);
      const at = next && props.steps.find((s) => (next.stepIds || []).includes(s.id));
      return at ? { beforeStepId: at.id, label: STRIP.now(next.no) } : null;
    });

    // 下半区放什么
    // 正在写梗概的是哪一张：新的一张（空白卡上不用点就是）、点开的只有梗概的那张。没在写是 null
    const composing = computed(() => {
      const blank = !props.steps.length && !props.chapters.length;
      if (props.view.stageId === "new" || (blank && !props.stages.length)) return { id: "", premise: "" };
      const id = props.view.stageId || (blank && props.draft?.forStage);
      const at = views.value.find((v) => v.stage.id === id && !v.steps.length);
      return at ? at.stage : null;
    });
    // 草稿是新加的那张的，或者就是点开的这张的
    const draftHere = computed(() => (composing.value && (!composing.value.id || composing.value.id === props.draft?.forStage) ? props.draft : null));
    const lower = computed(() => {
      if (props.view.route === "open") return "route";
      if (composing.value) return draftHere.value?.state === "draft" ? "draft" : "compose";
      return views.value.some((v) => v.stage.id === props.view.stageId) ? "stage" : "lists";
    });
    const compact = computed(() => lower.value !== "lists");
    const draftLabels = computed(() => (props.draft?.stages || []).map((_, i) => circled(props.stages.length + i + 1)));
    const composeLabel = computed(() => views.value.find((v) => v.stage.id === composing.value?.id)?.label || circled(props.stages.length + 1));
    const lastView = computed(() => views.value[views.value.length - 1] || null);

    // AI 开始推演：剧情路线图自己摊开。作者正在打字、有没存的字就不动他，只在路线图的开关上写一句
    const pushing = computed(() => !!props.run && ["push", "repush"].includes(props.run.kind) && props.run.state === "running");
    const typing = () => hasDrafts("card:", "stage:", "step:", "chapter:") || !!root.value?.querySelector("textarea:focus, input:focus");
    watch(pushing, (now) => now && !typing() && props.view.route !== "open" && go({ route: "open", chapterId: "" }));
    watch(() => props.card?.id, () => (outlineOpen.value = false));
    function toggleOutline(open) {
      outlineOpen.value = open;
      if (open) act("open-outline"); // 要能挑设定了
      if (open) go({ stageId: "", route: props.view.route === "open" ? "mini" : props.view.route });
    }
    function locate(stepId) {
      if (props.view.route !== "open") go({ route: "open" });
      nextTick(() => map.value?.locate(stepId));
    }
    function pickStage(id) {
      if (props.view.route === "open") {
        const first = views.value.find((v) => v.stage.id === id)?.steps[0];
        return first && map.value?.locate(first.step.id);
      }
      const drafted = drafting.value.some((g) => g.id === id) ? props.draft.forStage || "new" : id;
      go({ stageId: props.view.stageId === drafted ? "" : drafted });
    }
    const openStage = (id) => go({ chapterId: "", route: props.view.route === "open" ? "mini" : props.view.route, stageId: id });
    function openChapter(id, tab) {
      const c = props.chapters.find((x) => x.id === id);
      go({ chapterId: id, tab: tab || (c && c.status === "none" ? "outline" : "text") });
    }
    function setRoute(mode) {
      go({ route: mode, ...(mode === "open" ? { stageId: props.view.stageId === "new" ? "new" : "" } : {}) });
    }

    // 剧情路线图上的表单
    function startRepush({ stepId, index }) {
      const step = props.steps.find((s) => s.id === stepId);
      form.value = { kind: "repush", stepId, choice: index == null ? "" : step.options[index], optionIndex: index, rejoinId: redoPlan(props.steps, stepId, "").candidates[0] || "" };
    }
    const redo = computed(() => {
      const f = form.value;
      if (!f || f.kind !== "repush") return null;
      return { fromStepId: f.stepId, toStepId: f.rejoinId || null, candidates: redoPlan(props.steps, f.stepId, f.rejoinId).candidates, optionIndex: f.optionIndex };
    });
    const insertAfterNo = computed(() => (form.value?.afterStepId ? stepNumbers.value.get(form.value.afterStepId) : 0));
    // 成了才收起表单；等的时候可能已经换了卡，收的是交出去的那一张
    async function submitForm(action) {
      const cardId = props.card.id;
      await props.perform(action);
      delete forms[cardId];
    }

    function onNext(a) {
      if (a.key === "open-prev") return openChapter(a.chapterId, "text");
      if (a.key === "push") return act("push");
      if (a.key === "stop") return props.perform({ type: "stop" });
      if (a.key === "add-step") return addStep();
      return props.perform({ type: { plan: "plan-chapters", write: "write-chapter", resume: "resume-chapter", rewrite: "rewrite-chapter" }[a.key], ...(a.chapterId && { chapterId: a.chapterId }) });
    }
    // 作者自己写一步，排在最后
    function addStep() {
      form.value = { kind: "add" };
      setRoute("open");
    }
    // 写梗概、看草稿的那一块：这几件做成了就收起来，回到章和待处理
    const CLOSING = ["stage-save", "delete-stage", "draft-accept", "draft-drop"];
    async function performStage(action) {
      const made = await props.perform(action);
      if (CLOSING.includes(action.type)) go({ stageId: "" });
      return made;
    }
    const editCard = (field) => (value) => props.perform({ type: "edit-card", field, value });

    return {
      root, map, outlineOpen, form, pushing, go, act, views, stripViews, layout, routeSteps, zones, stepNumbers, chapter, todo, progress, plan, now, lower, compact, composing, composeLabel, draftHere, draftLabels, lastView, redo, insertAfterNo,
      toggleOutline, locate, pickStage, openStage, openChapter, setRoute, startRepush, submitForm, onNext, performStage, addStep, editCard, circled, refOf, HEAD, STEP_FORM,
    };
  },
  template: `
    <div ref="root" class="cp" :aria-label="HEAD.cards">
      <StateBlock v-if="error" class="cp__state" kind="error" :text="error" @retry="$emit('retry')" />
      <StateBlock v-else-if="loading || !card" class="cp__state" kind="loading" />
      <template v-else>
        <CardHeader :card="card" :cards="cards" :progress="progress" :todo-count="todo" :rename="editCard('name')" :closable="closable"
                    @go="$emit('go', $event)" @new-card="act('new-card')" @close="$emit('close')"
                    @todo="go({ chapterId: '', stageId: '', route: view.route === 'open' ? 'mini' : view.route, filter: 'all' })" />

        <ChapterPane v-if="chapter" :chapter="chapter" :chapters="chapters" :detail="chapterDetail" :views="views" :tab="view.tab" :notes="notes" :perform="perform"
                     @update:tab="go({ tab: $event })" @back="go({ chapterId: '' })" @open-chapter="openChapter($event)" @open-stage="openStage"
                     @go="$emit('go', $event)" @act="$emit('act', $event)" @retry="act('reload-chapter', { chapterId: chapter.id })" />

        <template v-else>
          <section class="ui-card cp-top" data-land :aria-label="card.name">
            <CardOutline :card="card" :expanded="outlineOpen" :setting-options="settingOptions" :save="editCard('premise')" :perform="perform"
                         @update:expanded="toggleOutline" @promote="act('promote-ask')" @quote="act('quote', { what: 'premise' })" @go="$emit('go', $event)" />
            <StageStrip :views="stripViews" :layout="layout" :lines="lines" :step-numbers="stepNumbers" :selected-id="lower === 'stage' ? view.stageId : composing ? composing.id || (lower === 'draft' && draftHere.forStage) || 'new' : ''"
                        :route="view.route" :compact="compact" :review="card.phase === 'review'" :pushing="pushing" @pick="pickStage"
                        @add="go({ stageId: view.stageId === 'new' ? '' : 'new', route: view.route === 'open' ? 'mini' : view.route })"
                        @update:route="setRoute" @line="$emit('go', refOf('line', $event))" @locate="locate" />
          </section>

          <RouteMap ref="map" :mode="view.route" :selected="view.stepId" :seek="view.seek" :route-id="card.id" :steps="routeSteps" :zones="zones" :lines="lines"
                    :origin="{ text: card.origin || '' }" :now="now" :redo="redo" :active-zone-id="view.stageId" :perform="perform"
                    @update:mode="setRoute" @update:selected="go({ stepId: $event })" @zone="openStage" @go="$emit('go', $event)"
                    @insert="form = { kind: 'insert', afterStepId: $event.afterStepId }" @switch="startRepush" @add-option="startRepush"
                    @rejoin="form && (form.rejoinId = $event.stepId)">
            <template #actions><button type="button" class="ui-lk ui-lk--s" :disabled="!!run" @click="addStep">{{ STEP_FORM.open }}</button></template>
            <template v-if="form" #panel>
              <RepushForm v-if="form.kind === 'repush'" :key="form.stepId" v-model:rejoin-id="form.rejoinId" :steps="steps" :step-id="form.stepId"
                          :start-choice="form.choice" :perform="perform" :save="submitForm" @cancel="form = null" />
              <StepForm v-else-if="form.kind === 'add'" :card-id="card.id" :no="steps.length + 1" :save="submitForm" @cancel="form = null" />
              <InsertForm v-else :key="form.afterStepId || 'start'" :card-id="card.id" :after-step-id="form.afterStepId" :after-no="insertAfterNo" :save="submitForm" @cancel="form = null" />
            </template>
          </RouteMap>

          <StageCompose v-if="lower === 'compose'" :key="composing.id" :card-id="card.id" :stage="composing" :label="composeLabel" :draft="draftHere" :closable="stages.length > 0"
                        :perform="performStage" @cancel="go({ stageId: '' })" />
          <StageDraft v-else-if="lower === 'draft'" :card-id="card.id" :draft="draftHere" :labels="draftLabels" :step-numbers="stepNumbers"
                      :after-name="lastView ? lastView.label + ' ' + lastView.stage.name : ''" :perform="performStage" />
          <StageDetail v-else-if="lower === 'stage'" :key="view.stageId" :views="views" :stage-id="view.stageId" :chapters="chapters" :lines="lines" :perform="perform"
                       @close="go({ stageId: '' })" @open-stage="openStage" @open-chapter="openChapter($event)" />
          <div v-else-if="lower === 'lists'" class="cp-low">
            <ChapterList :chapters="chapters" :step-numbers="stepNumbers" :has-steps="steps.length > 0" :perform="perform" @open="openChapter($event)" />
            <InboxPanel :items="inbox" :filter="view.filter" :blank="!steps.length" :perform="perform" @update:filter="go({ filter: $event })"
                        @go="$emit('go', $event)" @discuss="act('discuss', { id: $event })" />
          </div>
        </template>

        <NextBar :key="card.id" :plan="plan" :act="onNext" />
      </template>
    </div>`,
};
