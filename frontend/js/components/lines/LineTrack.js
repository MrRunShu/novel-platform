import { computed } from "vue";
import { lineKindKey } from "../../labels.js";

// 一条线的细线和最近几个节点（线库页的行、线库栏的小卡共用）：伏笔空心、进展实心、收束打结 ✓；
// 没完的线最新的节点慢慢呼吸。线色取自外层元素的 --lc / --lh（见 lineColors.js）。
// kinds 是最近几条已确认记录的种类，从早到晚；节点在细线上等距，不代表章号的远近。
export default {
  props: {
    kinds: { type: Array, default: () => [] },
    closed: Boolean,
    delay: { type: Number, default: 0 }, // 进页动画开始前等多少秒（只在页面第一次出现时有动画，见样式 .lines--intro）
  },
  setup(props) {
    const nodes = computed(() => {
      const n = props.kinds.length;
      return props.kinds.map((label, i) => ({
        key: lineKindKey(label),
        left: n === 1 ? 50 : 8 + (84 * i) / (n - 1),
        live: !props.closed && i === n - 1,
      }));
    });
    const span = computed(() => (nodes.value.length > 1 ? { left: nodes.value[0].left, width: nodes.value.at(-1).left - nodes.value[0].left } : null));
    return { nodes, span };
  },
  template: `
    <span class="ltrack" :class="{ 'ltrack--closed': closed }" :style="{ '--d': delay + 's' }" aria-hidden="true">
      <span class="ltrack__base"></span>
      <span v-if="span" class="ltrack__line" :style="{ left: span.left + '%', width: span.width + '%' }"></span>
      <span v-for="(n, i) in nodes" :key="i" class="ltrack__node" :class="['ltrack__node--' + n.key, { 'ltrack__node--live': n.live }]"
            :style="{ left: n.left + '%', '--i': i }">{{ n.key === 'end' ? '✓' : '' }}</span>
    </span>`,
};
