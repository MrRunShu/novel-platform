import { computed } from "vue";
import LineTags from "./LineTags.js";
import { LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";

// 一章涉及的线：线色点 + 线名（这一章计划收了这条线就跟一个「收线」小字）。卡页章表每章一行、聚焦页章的细节共用。
// lines 是后端 GET chapters 解析好的 [{line_id, name, serial, note, closes_line, state}]；detail 给了就把本章对这条线的说明也写出来。
// state 不空是还没被作者确认的新线候选，用虚线描边区分。没有线就什么都不画。
export default {
  components: { LineTags },
  props: {
    lines: { type: Array, default: () => [] },
    detail: Boolean,
  },
  setup(props) {
    const items = computed(() => props.lines.map((l) => ({ ...l, vars: lineVars(l.serial) })));
    return { items, L: LINES.chapterLines };
  },
  template: `
    <span v-if="items.length" class="clines" role="list" :aria-label="L.title">
      <span v-for="l in items" :key="l.line_id" class="cline" :class="{ 'cline--pending': l.state }" :style="l.vars" role="listitem" :title="l.note || null">
        <span class="cline__dot" aria-hidden="true"></span>
        <span class="serif cline__name">{{ l.name }}</span><LineTags :line="l" />
        <span v-if="l.closes_line" class="cline__kind">{{ L.closesLine }}</span>
        <span v-if="l.state" class="cline__kind">{{ L.pending }}</span>
        <span v-if="detail && l.note" class="cline__note">{{ l.note }}</span>
      </span>
    </span>`,
};
