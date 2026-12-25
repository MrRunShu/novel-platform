import { computed } from "vue";
import { CHANGE, PAGE } from "./labels.js";

// 变化记录里的一行：第几章（点了去正文那一章）、哪一样东西、从什么变成什么、为什么、原文。能做的事放默认插槽。
export default {
  props: { row: { type: Object, required: true }, what: { type: String, default: "" } }, // row：changes.js 的 changeRows 的一项
  emits: ["chapter"],
  setup(props) {
    const chapter = computed(() => {
      const c = props.row.change.chapter;
      return { text: !c ? CHANGE.opening : c.deleted ? CHANGE.chapterGone : PAGE.chapter(c.number), gone: !c || c.deleted };
    });
    return { chapter, CHANGE };
  },
  template: `
    <div class="wp-hvr">
      <button type="button" class="wp-ch" :class="{ 'wp-rep': row.sameChapter }" :disabled="chapter.gone" :title="CHANGE.goChapter" @click="$emit('chapter')">{{ chapter.text }}</button>
      <div class="wp-b">
        <div v-if="what" class="wp-what">{{ what }}</div>
        <div class="wp-ftx"><template v-if="row.from"><span class="wp-from">{{ row.from }}</span><span class="wp-ar">→</span></template><span class="wp-to">{{ row.to }}</span></div>
        <div v-if="row.change.why" class="wp-y">{{ row.change.why }}</div>
        <button v-if="row.change.quote" type="button" class="wp-quote" :title="CHANGE.goChapter" @click="$emit('chapter')">{{ row.change.quote }}</button>
        <slot /></div></div>`,
};
