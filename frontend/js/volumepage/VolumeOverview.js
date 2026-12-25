import { computed } from "vue";
import { GEO, roadState } from "../route/layout.js";
import { NO_LINE_COLOR } from "../ui/index.js";
import { MAP, VOLUME } from "./labels.js";

const LEAD = 110; // 左边起点那几行字不画了，收掉这么宽
const EDGE = 40;

// 整卷视图：同一条路横着压进一屏，只留圆点、线的起伏、每张卡的名字。停在圆点上出变故，点了走到那一步。
export default {
  props: {
    layout: { type: Object, required: true },
    steps: { type: Array, required: true },
    zones: { type: Array, required: true },
    lines: { type: Array, required: true },
    now: { type: Object, default: null },
  },
  emits: ["step", "zone"],
  setup(props) {
    const from = GEO.x0 - LEAD - EDGE;
    const width = computed(() => props.layout.width - from + EDGE);
    const pc = (x) => ((x - from) / width.value) * 100 + "%";
    const colorOf = (step) => props.lines.find((l) => l.id === step.lineId)?.color;
    const roads = computed(() => {
      const { nodes, tail } = props.layout;
      const out = nodes.map((n, i) => ({ key: n.id, d: n.path, owner: props.steps[i - 1] || props.steps[i] }));
      if (tail) out.push({ key: "tail", d: tail.path, owner: props.steps[props.steps.length - 1] });
      return out.map((r) => ({ key: r.key, d: r.d, color: colorOf(r.owner) || NO_LINE_COLOR, hollow: roadState(r.owner) === "hollow" }));
    });
    const bands = computed(() => props.layout.zones.map((z) => {
      const left = z.index ? z.x : from;
      return { ...z, left: pc(left), size: ((z.x + z.width - left) / width.value) * 100 + "%", card: props.zones.find((c) => c.id === z.id) };
    }));
    const dots = computed(() => props.layout.nodes.filter((n) => n.hasEvent).map((n) => {
      const step = props.steps[n.index];
      const at = (n.x - from) / width.value;
      const color = colorOf(step) || "var(--ui-ink-3)";
      const look = step.written !== false ? { background: color } : { border: "2.5px solid " + color, background: "var(--ui-surface)" };
      const no = props.zones.find((z) => z.id === step.stageId).no;
      return { id: n.id, at: { left: pc(n.x), top: n.y + "px" }, look, side: at < 0.14 ? "vp-toright" : at > 0.84 ? "vp-toleft" : "", label: MAP.step(no, step.no), event: step.event };
    }));
    const nowAt = computed(() => {
      const node = props.now && props.layout.nodes.find((n) => n.id === props.now.beforeStepId);
      return node ? pc(node.x - node.labelWidth / 2) : "";
    });
    return { from, width, roads, bands, dots, nowAt, GEO, VOLUME };
  },
  template: `
    <div class="vp-whole">
      <button v-for="b in bands" :key="b.id" type="button" class="vp-band" :class="{ 'vp-alt': b.index % 2, 'vp-bandblank': b.empty }" :style="{ left: b.left, width: b.size }"
              :title="b.card.no + ' ' + (b.card.name || VOLUME.unnamed)" @click="$emit('zone', b.id)"><span class="ui-one"><b>{{ b.card.no }}</b>{{ b.card.name || VOLUME.unnamed }}</span></button>
      <i v-if="nowAt" class="vp-nowline" :style="{ left: nowAt }"><b>{{ now.label }}</b></i>
      <div class="vp-wholebody" :style="{ height: GEO.height + 'px' }">
        <svg :viewBox="from + ' 0 ' + width + ' ' + GEO.height" preserveAspectRatio="none" aria-hidden="true"><template v-for="r in roads" :key="r.key">
          <path :d="r.d" :stroke="r.color" stroke-width="5"></path><path v-if="r.hollow" :d="r.d" class="vp-hollow" stroke-width="2"></path></template></svg>
        <button v-for="d in dots" :key="d.id" type="button" class="vp-wdot" :class="d.side" :style="d.at" :aria-label="d.label + ' ' + d.event" @click="$emit('step', d.id)">
          <i :style="d.look"></i><span class="vp-wtip"><u>{{ d.label }}</u>{{ d.event }}</span></button>
      </div>
    </div>`,
};
