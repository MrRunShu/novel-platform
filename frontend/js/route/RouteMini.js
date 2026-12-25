import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { ROUTE } from "../labels/route.js";
import { GEO, miniPercent, roadState, stepNumber } from "./layout.js";

const DENSE_OVER = 40; // 步超过这么多，圆点缩小
const TICKS_OVER = 100; // 再多：不标阶段号，改成每 10 步标一个步号

// 收着的剧情路线图：一条 46 高的细路。点圆点直接摊开到那一步。
export default {
  props: {
    layout: { type: Object, required: true },
    steps: { type: Array, required: true },
    zones: { type: Array, required: true },
    lines: { type: Array, required: true },
    meta: { type: String, default: "" },
  },
  emits: ["open", "step"],
  setup(props) {
    const pc = (x) => miniPercent(x, props.layout.width) + "%";
    const color = computed(() => new Map(props.lines.map((l) => [l.id, l.color])));
    const zoneNo = computed(() => new Map(props.zones.map((z) => [z.id, z.no])));
    const model = computed(() => {
      const { nodes } = props.layout;
      const many = nodes.length > TICKS_OVER;
      return {
        dense: nodes.length > DENSE_OVER,
        segs: nodes.map((n, i) => ({ id: n.id, left: pc(n.roadFrom), right: pc(n.x), state: roadState(props.steps[i - 1] || props.steps[i]) })),
        dots: nodes.filter((n) => n.hasEvent).map((n) => ({ id: n.id, left: pc(n.x), color: color.value.get(props.steps[n.index].lineId), tip: ROUTE.stepTip(stepNumber(props.steps, n.index), props.steps[n.index].event) })),
        marks: many
          ? nodes.filter((n) => (n.index + 1) % 10 === 0).map((n) => ({ key: n.id, left: pc(n.x), text: n.index + 1 }))
          : nodes.filter((n) => n.index === 0 || n.newStage).map((n) => ({ key: n.id, left: pc(n.roadFrom + 6), text: zoneNo.value.get(n.stageId) })).filter((m) => m.text),
      };
    });
    return { model, pc, GEO, ROUTE, COMMON };
  },
  template: `
    <section class="ui-card rt rt-mini" :class="{ 'rt-mini--dense': model.dense }" :aria-label="COMMON.route">
      <span class="ui-kick">{{ COMMON.route }}</span><span class="ui-pm">{{ meta }}</span>
      <div class="rt-mini__track">
        <i v-for="s in model.segs" :key="s.id" :data-into="s.id" class="rt-mini__seg" :class="'rt-mini__seg--' + s.state" :style="{ left: s.left, width: 'calc(' + s.right + ' - ' + s.left + ')' }"></i>
        <i class="rt-mini__origin" :style="{ left: pc(GEO.x0) }"></i>
        <span v-for="m in model.marks" :key="m.key" class="rt-mini__no" :style="{ left: m.left }">{{ m.text }}</span>
        <button v-for="d in model.dots" :key="d.id" type="button" class="rt-mini__dot" :style="{ left: d.left, '--rt-dot': d.color }" :title="d.tip" :aria-label="d.tip" @click="$emit('step', d.id)"><i></i></button>
      </div>
      <button type="button" class="ui-lk ui-lk--s" @click="$emit('open')">{{ ROUTE.open }}</button>
    </section>`,
};
