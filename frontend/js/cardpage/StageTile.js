import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { clipPolygon, stageSilhouette } from "../route/layout.js";
import { STRIP } from "./labels.js";
import { firstSentence } from "./model.js";

// 一张阶段卡（那一排里的一格）：编号和章、小图（这一段的高低起伏）、名字、小签、一句介绍、一格一章的小方块。
// 只画，点了发 pick。view 是 model.js 的 stageViews 的一项；layout 是整张卡的路线排布（小图从它来）。
export default {
  props: {
    view: { type: Object, required: true },
    layout: { type: Object, required: true },
    lineColors: { type: Object, required: true }, // Map：线的 id → 颜色
    selected: Boolean,
  },
  emits: ["pick"],
  setup(props) {
    const stage = computed(() => props.view.stage);
    const blank = computed(() => !props.view.steps.length);
    const draft = computed(() => stage.value.state === "draft");
    const waiting = computed(() => draft.value || (props.view.steps.length > 0 && props.view.steps.every((s) => s.step.unconfirmed)));
    const picture = computed(() => {
      const all = stageSilhouette(props.layout, stage.value.id);
      const done = props.view.writtenSteps ? stageSilhouette(props.layout, stage.value.id, props.view.writtenSteps) : null;
      const colorOf = new Map(props.view.steps.map((s) => [s.step.id, props.lineColors.get(s.step.lineId)]));
      return { all: clipPolygon(all.points), done: done ? clipPolygon(done.points) : "", dots: all.dots.map((d) => ({ ...d, color: colorOf.get(d.id) })) };
    });
    const meta = computed(() => {
      const v = props.view;
      if (v.chapterSpan) return COMMON.chaptersShort(v.chapterSpan.from, v.chapterSpan.to);
      if (draft.value && stage.value.estChapters) return STRIP.about(stage.value.estChapters);
      if (v.steps.length) return COMMON.steps(v.steps.length);
      return stage.value.estChapters ? STRIP.about(stage.value.estChapters) : STRIP.blank;
    });
    const tag = computed(() => {
      if (draft.value) return { text: STRIP.tag.draft, check: false };
      if ((stage.value.rewritten || []).length) return { text: STRIP.tag.rewritten, check: false };
      if (stage.value.needsCheck) return { text: STRIP.tag.check, check: true };
      return null;
    });
    const name = computed(() => stage.value.name || (blank.value ? STRIP.blankName : COMMON.unnamed));
    const sentence = computed(() => firstSentence(stage.value.intro) || firstSentence(stage.value.premise));
    return { stage, blank, draft, waiting, picture, meta, tag, name, sentence, COMMON };
  },
  template: `
    <button type="button" class="cp-tile" :data-stage="stage.id" :aria-pressed="selected" :title="view.label + ' ' + name"
            :class="{ 'cp-tile--on': selected, 'cp-tile--cur': view.current, 'cp-tile--blank': blank, 'cp-tile--draft': draft, 'cp-tile--ai': waiting }" @click="$emit('pick', stage.id)">
      <span class="cp-tile__meta"><span class="cp-tile__no">{{ view.label }}</span><span class="ui-sp"></span><span class="ui-one">{{ meta }}</span></span>
      <span class="cp-tile__pic">
        <template v-if="!blank">
          <i class="cp-tile__sil" :class="{ 'cp-tile__sil--ai': waiting }" :style="{ clipPath: picture.all }"></i>
          <i v-if="picture.done" class="cp-tile__sil cp-tile__sil--done" :style="{ clipPath: picture.done }"></i>
          <i v-for="d in picture.dots" :key="d.id" class="cp-tile__dot" :style="{ left: d.x + '%', top: d.y + '%', background: d.color }"></i>
          <span v-if="view.current" class="cp-tile__cur">{{ COMMON.current }}</span>
        </template>
        <span v-else class="cp-tile__plus" aria-hidden="true">＋</span>
      </span>
      <span class="cp-tile__name" :class="{ 'cp-tile__name--empty': !stage.name }">{{ name }}</span>
      <span v-if="tag" class="cp-tile__tag" :class="{ 'cp-tile__tag--check': tag.check }">{{ tag.text }}</span>
      <span v-if="sentence" class="cp-tile__line ui-one">{{ sentence }}</span>
      <span class="cp-tile__pips" aria-hidden="true"><i v-for="c in view.chapters" :key="c.id" :class="'cp-tile__pip--' + c.status"></i></span>
    </button>`,
};
