import { computed } from "vue";
import { LINES } from "../../labels.js";

// 线名旁的三种标签：主线、长线、参照线（一条线可以同时是几种）。线的对象带 is_main / is_long / is_reference 就能用；
// 没有这三个字段的（旧数据、接口没给）什么都不画。线名旁一排放得下：每个标签不换行，整排不换行。
export default {
  props: { line: { type: Object, required: true } },
  setup(props) {
    const tags = computed(() =>
      [
        props.line.is_main && { key: "main", text: LINES.tags.main },
        props.line.is_long && { key: "long", text: LINES.tags.long },
        props.line.is_reference && { key: "reference", text: LINES.tags.reference },
      ].filter(Boolean),
    );
    return { tags };
  },
  template: `<span v-if="tags.length" class="ltags"><span v-for="t in tags" :key="t.key" class="ltag" :class="'ltag--' + t.key">{{ t.text }}</span></span>`,
};
