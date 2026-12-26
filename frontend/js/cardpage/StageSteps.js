import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { EditInPlace, LinePicker, Popover, StateBlock, lineMap, useTask } from "../ui/index.js";
import StepCells from "./StepCells.js";
import { STAGE } from "./labels.js";
import { chapterBlocks, span } from "./model.js";

// 展开一张阶段卡时的左栏：按章排。每一章先是章名、写没写、两三句介绍（能改），下面是这一章里的步。
// 一步一块：最左 6px 竖条是线色（连着几步同一条线就接成一根），上面一行步号和线名，下面三格。
// 改字、换线、新建线、从此处拆分都走 perform（等结果），没做成的原因写在那一步下面；看某一章发 open-chapter。
export default {
  components: { EditInPlace, LinePicker, Popover, StateBlock, StepCells },
  props: {
    view: { type: Object, required: true }, // 这张阶段卡（model.js 的 stageViews 的一项）
    chapters: { type: Array, required: true },
    lines: { type: Array, default: () => [] },
    perform: { type: Function, required: true },
  },
  emits: ["open-chapter"],
  setup(props) {
    const menuFor = ref(""); // 哪一步的换线小窗开着
    const { busy, error, run, clear } = useTask();
    const doing = ref(""); // 正在办、或者没办成的是哪一步的事
    const lineOf = computed(() => lineMap(props.lines));
    const blocks = computed(() => {
      const own = new Set(props.view.steps.map((s) => s.step.id));
      const flat = props.view.steps;
      return chapterBlocks(flat, props.chapters).map((block) => ({
        heads: block.heads.map((c) => ({ chapter: c, crosses: (c.stepIds || []).some((id) => !own.has(id)) })),
        steps: block.steps.map((item) => {
          const i = flat.findIndex((s) => s.step.id === item.step.id);
          const lineId = item.step.lineId || "";
          const line = lineOf.value.get(lineId) || null;
          const many = span(item.chapters.map((c) => c.no));
          return {
            ...item,
            index: i,
            line,
            barStart: i === 0 || (flat[i - 1].step.lineId || "") !== lineId,
            barEnd: i === flat.length - 1 || (flat[i + 1].step.lineId || "") !== lineId,
            style: line ? { "--cp-lc": line.color, "--cp-ink": line.ink } : null,
            label: STAGE.stepNo(item.no) + (many && many.from !== many.to ? " " + STAGE.spans(COMMON.chapters(many.from, many.to)) : ""),
          };
        }),
      }));
    });
    const saveStory = (chapter) => (text) => props.perform({ type: "edit-chapter", chapterId: chapter.id, field: "story", value: text });
    const saveStep = (step) => (field, text) => props.perform({ type: "edit-step", stepId: step.id, field, value: text });
    async function act(type, stepId, more) {
      doing.value = stepId;
      if (await run(() => props.perform({ type, ...more }))) menuFor.value = "";
    }
    const assign = (stepId, lineId) => act("assign-line", stepId, { stepIds: [stepId], lineId });
    const createLine = (stepId, line) => act("create-line", stepId, { stepIds: [stepId], ...line });
    const split = (stepId) => act("split-stage", stepId, { stepId });
    function toggleMenu(stepId) {
      clear();
      menuFor.value = menuFor.value === stepId ? "" : stepId;
    }
    return { menuFor, busy, error, doing, blocks, saveStory, saveStep, assign, createLine, split, toggleMenu, COMMON, STAGE };
  },
  template: `
    <div class="cp-steps" data-scroll="list">
      <StateBlock v-if="!view.steps.length" kind="empty" :text="STAGE.noSteps" />
      <section v-for="(b, k) in blocks" :key="k" class="cp-block">
        <div v-for="h in b.heads" :key="h.chapter.id" class="cp-chap" :data-chapter="h.chapter.id">
          <div class="cp-chap__head">
            <b>{{ COMMON.chapter(h.chapter.no) }}</b>
            <button type="button" class="cp-chap__name ui-one" :title="h.chapter.title" @click="$emit('open-chapter', h.chapter.id)">{{ h.chapter.title || COMMON.chapter(h.chapter.no) }}</button>
            <span class="ui-kd ui-kd--s" :class="{ 'ui-kd--ok': h.chapter.status !== 'none' }">{{ STAGE.status[h.chapter.status] }}</span>
            <span v-if="h.chapter.outOfDate" class="ui-kd ui-kd--s ui-kd--off">{{ STAGE.stale }}</span>
            <span class="ui-sp"></span>
            <button type="button" class="ui-lk ui-lk--gray ui-lk--s" @click="$emit('open-chapter', h.chapter.id)">{{ COMMON.see }}</button>
          </div>
          <EditInPlace class="cp-chap__story" :keep="'chapter:' + h.chapter.id + '/story'" :value="h.chapter.story || ''" :label="STAGE.story" :placeholder="STAGE.storyEmpty" :save="saveStory(h.chapter)" multiline work>
            <span class="cp-chap__text" :class="{ 'cp-chap__text--empty': !h.chapter.story }">{{ h.chapter.story || STAGE.storyEmpty }}</span></EditInPlace>
          <div v-if="h.crosses" class="cp-chap__note">{{ STAGE.crossStage }}</div>
        </div>
        <div v-if="!b.heads.length && b.steps.length && !b.steps[0].chapters.length" class="cp-chap cp-chap--none"><div class="cp-chap__head"><span class="cp-lab">{{ COMMON.noChapter }}</span></div></div>
        <div v-for="s in b.steps" :key="s.step.id" class="cp-step" :data-step="s.step.id" :style="s.style" :class="{ 'cp-step--menu': menuFor === s.step.id }">
          <i class="cp-step__bar" :class="{ 'cp-step__bar--line': s.line, 'cp-step__bar--start': s.barStart, 'cp-step__bar--end': s.barEnd }" aria-hidden="true"></i>
          <div class="cp-step__top">
            <span class="cp-step__no">{{ s.label }}</span>
            <Popover class="cp-step__linewrap" data-needs="lines" :open="menuFor === s.step.id" :width="236" menu :label="STAGE.changeLine" @close="menuFor = ''">
              <template #trigger><button type="button" class="cp-step__line" :class="{ 'cp-step__line--none': !s.line }" :title="STAGE.changeLine" :aria-expanded="menuFor === s.step.id"
                                         @click="toggleMenu(s.step.id)">{{ s.line ? s.line.name : STAGE.addLine }}</button></template>
              <LinePicker :lines="lines" :exclude="s.line ? [s.line.id] : []" :allow-none="!!s.line" allow-new :busy="busy" @pick="assign(s.step.id, $event)" @create="createLine(s.step.id, $event)" />
            </Popover>
            <span class="ui-sp"></span>
            <span v-if="s.step.outOfDate" class="ui-kd ui-kd--s ui-kd--off">{{ STAGE.stale }}</span>
            <button v-if="s.index > 0" type="button" class="cp-step__split" data-needs="stage" :disabled="busy" @click="split(s.step.id)">{{ STAGE.splitHere }}</button>
          </div>
          <span v-if="error && doing === s.step.id" class="fm-warn" role="alert">{{ error }}</span>
          <StepCells :step="s.step" :save="saveStep(s.step)" />
        </div>
      </section>
    </div>`,
};
