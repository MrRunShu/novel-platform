import { computed } from "vue";
import { GEO } from "./layout.js";

// 图上轻的那一层：选中的那一步、多选的几步、固定住的那条线、正在改走的那根灰短线。
// 这些变得勤，单独一层画，底下重的那一层（RouteLayer）不用跟着重画。
export default {
  props: {
    layout: { type: Object, required: true },
    draw: { type: Object, required: true },
    width: { type: Number, required: true },
    selectedId: { type: String, default: "" },
    pickedIds: { type: Array, default: () => [] },
    pinnedKey: { type: String, default: "" }, // 线卡固定住的那条线（draw.groups 里的 key）
    switching: { type: Object, default: null }, // { stepId, index }：正要改走的那一条没选的选项
  },
  setup(props) {
    const marked = computed(() => new Set([props.selectedId, ...props.pickedIds].filter(Boolean)));
    const picked = computed(() => new Set(props.pickedIds));
    const rings = computed(() => props.layout.nodes.filter((n) => marked.value.has(n.id)).map((n) => ({ id: n.id, x: n.x, y: n.y, picked: picked.value.has(n.id), tick: !n.hasEvent })));
    const boxes = computed(() => [
      ...props.draw.labels.filter((l) => marked.value.has(l.node.id)).map((l) => ({ key: "l" + l.node.id, ...l.box })),
      ...props.draw.caps.filter((c) => marked.value.has(c.owner.id)).map((c) => ({ key: "c" + c.owner.id, ...c.box })),
    ]);
    const roads = computed(() => props.draw.groups.flatMap((g) => g.roads.filter((r) => picked.value.has(r.ownerId)).map((r) => ({ d: r.d, tail: r.tail }))));
    const pinned = computed(() => props.draw.groups.find((g) => g.key === props.pinnedKey && g.line) || null);
    const stub = computed(() => {
      const n = props.switching && props.layout.nodes.find((x) => x.id === props.switching.stepId);
      const deg = n && n.stubs[props.switching.index];
      return deg == null ? null : { x: n.x, y: n.y, deg };
    });
    return { rings, boxes, roads, pinned, stub, GEO };
  },
  template: `
    <i v-for="b in boxes" :key="b.key" class="rt-on-box" :style="{ left: b.x + 'px', top: b.y + 'px', width: b.width + 'px', height: b.height + 'px' }"></i>
    <svg class="rt-svg rt-svg--over" :width="width" :height="GEO.height" aria-hidden="true">
      <path v-for="(r, k) in roads" :key="k" class="rt-road rt-road--picked" :d="r.d" />
      <g v-if="pinned" class="rt-line rt-line--pinned" :style="{ '--rt-lc': pinned.color }">
        <template v-for="(r, k) in pinned.roads" :key="k">
          <path class="rt-road" :class="'rt-road--' + r.state" :d="r.d" /><path v-if="r.state === 'hollow'" class="rt-road rt-road--core" :d="r.d" />
        </template>
      </g>
      <line v-if="stub" class="rt-stub rt-stub--switch" :x1="stub.x" :y1="stub.y" :x2="stub.x + 32" :y2="stub.y" :transform="'rotate(' + stub.deg + ' ' + stub.x + ' ' + stub.y + ')'" />
    </svg>
    <i v-for="r in rings" :key="r.id" class="rt-ring-mark" :class="{ 'rt-ring-mark--picked': r.picked, 'rt-ring-mark--tick': r.tick }" :data-ring="r.id" :style="{ left: r.x + 'px', top: r.y + 'px' }"></i>`,
};
