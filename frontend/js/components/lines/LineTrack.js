import { computed } from "vue";

// 一条线的细线和最近几个节点（线库页的行、线库栏的小卡共用）：节点都是实心点，收了这条线的那个打结 ✓；
// 没完的线最新的节点慢慢呼吸。线色取自外层元素的 --lc / --lh（见 lineColors.js）。
// nodes 是后端的 recent_nodes：最近几条已确认记录各自收没收这条线（布尔），从早到晚；节点在细线上等距，不代表章号的远近。
export default {
  props: {
    nodes: { type: Array, default: () => [] },
    closed: Boolean,
    delay: { type: Number, default: 0 }, // 进页动画开始前等多少秒（只在页面第一次出现时有动画，见样式 .lines--intro）
  },
  setup(props) {
    const dots = computed(() => {
      const n = props.nodes.length;
      return props.nodes.map((closesLine, i) => ({
        key: closesLine ? "end" : "step",
        left: n === 1 ? 50 : 8 + (84 * i) / (n - 1),
        live: !props.closed && i === n - 1,
      }));
    });
    const span = computed(() => (dots.value.length > 1 ? { left: dots.value[0].left, width: dots.value.at(-1).left - dots.value[0].left } : null));
    return { dots, span };
  },
  template: `
    <span class="ltrack" :class="{ 'ltrack--closed': closed }" :style="{ '--d': delay + 's' }" aria-hidden="true">
      <span class="ltrack__base"></span>
      <span v-if="span" class="ltrack__line" :style="{ left: span.left + '%', width: span.width + '%' }"></span>
      <span v-for="(n, i) in dots" :key="i" class="ltrack__node" :class="['ltrack__node--' + n.key, { 'ltrack__node--live': n.live }]"
            :style="{ left: n.left + '%', '--i': i }">{{ n.key === 'end' ? '✓' : '' }}</span>
    </span>`,
};
