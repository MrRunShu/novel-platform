import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { useTask } from "../ui/index.js";
import { CHAPTERS, NEXT } from "./labels.js";
import { foldChapters, nextChapter, span } from "./model.js";

// 章列表：一行一章。写完 3 章以上时前面的折成一行；下一章整行浅绿、多一行介绍。
// 点一行发 open（章的 id）：写过的先看正文，没写的先看章纲，由页面定。
export default {
  props: {
    chapters: { type: Array, required: true }, // [{ id, no, title, story, status: none | half | done, stepIds, outOfDate }]
    stepNumbers: { type: Object, required: true }, // Map：步的 id → 第几步
    hasSteps: Boolean,
    perform: { type: Function, required: true },
  },
  emits: ["open"],
  setup(props) {
    const unfolded = ref(false);
    const { busy, error, run } = useTask();
    const replan = () => run(() => props.perform({ type: "plan-chapters", replan: true }));
    const parts = computed(() => foldChapters(props.chapters));
    const next = computed(() => nextChapter(props.chapters));
    const done = computed(() => props.chapters.filter((c) => c.status === "done").length);
    const rows = computed(() => (unfolded.value ? [...parts.value.folded, ...parts.value.rows] : parts.value.rows));
    const side = (c) => {
      if (next.value && c.id === next.value.id) return c.status === "half" ? CHAPTERS.half : CHAPTERS.next;
      if (c.status !== "none") return "";
      const nos = (c.stepIds || []).map((id) => props.stepNumbers.get(id)).filter((n) => n != null);
      return nos.length ? NEXT.source(span(nos)) : "";
    };
    return { unfolded, parts, next, done, rows, side, busy, error, replan, COMMON, CHAPTERS };
  },
  template: `
    <section class="ui-card cp-pan cp-chapters" data-land :aria-label="CHAPTERS.title">
      <div class="cp-pan__head">
        <span class="ui-kick">{{ CHAPTERS.title }}</span><span v-if="chapters.length" class="ui-pm">{{ CHAPTERS.written(done, chapters.length) }}</span><span class="ui-sp"></span>
        <button v-if="chapters.length" type="button" class="ui-lk ui-lk--gray ui-lk--s" :title="CHAPTERS.replanTip" :disabled="busy" @click="replan">{{ busy ? COMMON.busy : CHAPTERS.replan }}</button>
      </div>
      <span v-if="error" class="fm-warn cp-pan__error" role="alert">{{ error }}</span>
      <div class="cp-pan__body" data-scroll="list">
        <div v-if="!chapters.length" class="cp-chapters__empty">{{ hasSteps ? CHAPTERS.empty : CHAPTERS.emptyNoSteps }}</div>
        <button v-if="parts.folded.length" type="button" class="cp-chrow cp-chrow--fold" :aria-expanded="unfolded" @click="unfolded = !unfolded">
          <span class="cp-no cp-no--done">✓</span><span>{{ CHAPTERS.folded(parts.folded[0].no, parts.folded[parts.folded.length - 1].no) }}</span><span>{{ unfolded ? CHAPTERS.fold : CHAPTERS.unfold }}</span></button>
        <button v-for="c in rows" :key="c.id" type="button" class="cp-chrow" :class="{ 'cp-chrow--next': next && c.id === next.id }" :data-chapter="c.id" @click="$emit('open', c.id)">
          <span class="cp-no" :class="'cp-no--' + c.status">{{ c.no }}</span>
          <span class="cp-chrow__main"><span class="cp-chrow__title ui-one">{{ c.title || COMMON.unnamed }}</span>
            <span v-if="next && c.id === next.id && c.story" class="cp-chrow__story">{{ c.story }}</span></span>
          <span class="cp-chrow__side" :class="{ 'cp-chrow__side--next': next && c.id === next.id }"><em v-if="c.outOfDate" class="ui-kd ui-kd--s ui-kd--off">{{ CHAPTERS.stale }}</em>{{ side(c) }}</span>
        </button>
      </div>
    </section>`,
};
