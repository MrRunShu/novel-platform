import { onUpdated, ref } from "vue";
import { STEP } from "../labels/base.js";
import { ROUTE } from "../labels/route.js";
import { Glyph, ResultMark } from "../ui/index.js";
import { GEO } from "./layout.js";

// 图上重的那一层：路、灰短线、圆点、字。只跟排布和步的内容有关。
// 选中、多选、线卡、左右移动都不在这里（在 RouteOverlay 和 RouteCanvas），所以点一下、鼠标划过都不会让这几百个元素重画；
// svg 上的 data-renders 记着重画过几次，测试靠它盯住这一条。
export default {
  components: { Glyph, ResultMark },
  props: {
    layout: { type: Object, required: true },
    steps: { type: Array, required: true },
    draw: { type: Object, required: true }, // RouteCanvas 算好的：groups、caps、labels
    lineOf: { type: Map, required: true },
    numbers: { type: Array, required: true }, // 每一步显示成第几步
    width: { type: Number, required: true },
    fresh: { type: Set, required: true }, // 刚到的步：路长出来、圆点弹出
    hitId: { type: String, default: "" }, // 定位到的那一步：闪几下
    dimmed: { type: Set, required: true }, // 正在重推的那一段：变淡
    candidates: { type: Set, required: true }, // 可以接回的步：黄圈
    rejoinId: { type: String, default: "" },
    uid: { type: String, required: true },
  },
  emits: ["step", "focus-step", "option", "road-enter", "road-move", "road-leave", "road-click"],
  setup() {
    const svg = ref(null);
    onUpdated(() => svg.value && (svg.value.dataset.renders = Number(svg.value.dataset.renders || 0) + 1));
    return { svg, GEO, ROUTE, STEP };
  },
  template: `
    <svg ref="svg" class="rt-svg rt-svg--roads" :width="width" :height="GEO.height" aria-hidden="true" data-renders="0">
      <defs v-if="layout.tail">
        <linearGradient :id="uid + '-fade'" gradientUnits="userSpaceOnUse" :x1="layout.tail.from" y1="0" :x2="layout.tail.to" y2="0">
          <stop offset="0" stop-color="#fff" /><stop offset="1" stop-color="#000" /></linearGradient>
        <mask :id="uid + '-mask'" maskUnits="userSpaceOnUse" :x="layout.tail.from - 10" y="-40" :width="layout.tail.to - layout.tail.from + 20" height="380">
          <rect :x="layout.tail.from - 10" y="-40" :width="layout.tail.to - layout.tail.from + 20" height="380" :fill="'url(#' + uid + '-fade)'" /></mask>
      </defs>
      <g v-for="g in draw.groups" :key="g.key" class="rt-line" :class="{ 'rt-line--named': !!g.line }" :style="{ '--rt-lc': g.color }">
        <g v-for="(r, k) in g.roads" :key="k" :mask="r.tail ? 'url(#' + uid + '-mask)' : null" :class="{ 'rt-dim': dimmed.has(r.into) }">
          <path class="rt-road" :d="r.d" :pathLength="fresh.has(r.into) ? 1 : null" :data-into="r.into || 'tail'" :data-owner="r.ownerId"
                :class="['rt-road--' + r.state, { 'rt-road--grow': fresh.has(r.into) }]" />
          <path v-if="r.state === 'hollow'" class="rt-road rt-road--core" :d="r.d" />
          <path class="rt-hit" :d="r.d" @pointerenter="$emit('road-enter', g, r, $event)" @pointermove="$emit('road-move', r, $event)"
                @pointerleave="$emit('road-leave')" @click="$emit('road-click', g, r, $event)" />
        </g>
      </g>
      <template v-for="n in layout.nodes" :key="n.id">
        <line v-for="(deg, k) in n.hasEvent ? n.stubs : []" :key="k" class="rt-stub" :class="{ 'rt-dim': dimmed.has(n.id) }" :x1="n.x" :y1="n.y"
              :x2="n.x + GEO.stub" :y2="n.y" :transform="'rotate(' + deg + ' ' + n.x + ' ' + n.y + ')'" />
        <line v-if="n.ask" class="rt-ask-line" :x1="n.x" :y1="n.y" :x2="n.ask.lineTo" :y2="n.y" />
      </template>
    </svg>
    <button v-for="c in draw.caps" :key="'c' + c.owner.id" type="button" class="rt-cap" :data-cap="c.owner.id"
            :class="{ 'rt-cap--new': fresh.has(c.grow), 'rt-dim rt-dim--text': dimmed.has(c.grow) }"
            :style="{ left: c.box.x + 'px', top: c.box.y + 'px', width: c.box.width + 'px', height: c.box.height + 'px' }"
            :title="(c.owner.choice || '') + (c.cap.result ? ' → ' + c.owner.result.text : '')" @click="$emit('step', c.owner.id, $event)">
      <span v-if="c.cap.choice" class="rt-cap__l1"><Glyph name="bent" :size="14" />{{ c.cap.choice }}</span>
      <span v-if="c.cap.result" class="rt-cap__l2"><ResultMark :kind="c.cap.result.ok ? 'ok' : 'bad'" />{{ c.cap.result.text }}</span>
    </button>
    <button v-for="l in draw.labels" :key="'l' + l.node.id" type="button" class="rt-label" :data-label="l.node.id"
            :class="{ 'rt-label--new': fresh.has(l.node.id), 'rt-dim rt-dim--text': dimmed.has(l.node.id) }"
            :style="{ left: l.box.x + 'px', width: l.box.width + 'px', bottom: GEO.height - l.box.y - l.box.height + 'px' }" :title="l.step.event" @click="$emit('step', l.node.id, $event)">
      <span v-if="l.node.line1" class="rt-label__l1">{{ l.node.line1 }}</span><b class="rt-label__l2">{{ l.node.line2 }}</b>
      <em v-if="l.node.id === rejoinId" class="ui-kd ui-kd--s ui-kd--ai rt-label__tag">{{ ROUTE.rejoinHere }}</em>
      <em v-else-if="l.step.badge" class="ui-kd ui-kd--s rt-label__tag" :class="l.step.badge === 'mine' ? '' : l.step.badge === 'changed' ? 'ui-kd--dark' : 'ui-kd--ai'">{{ ROUTE.badge[l.step.badge] }}</em>
      <em v-for="x in l.extra" :key="x.id" class="ui-linechip ui-linechip--tag rt-label__tag" :style="{ '--ui-line-color': x.color }"><span class="ui-linechip__name">{{ x.name }}</span></em>
    </button>
    <template v-for="(n, i) in layout.nodes" :key="'d' + n.id">
      <button type="button" class="rt-dot" :style="{ left: n.x + 'px', top: n.y + 'px', '--rt-dot': lineOf.get(steps[i].lineId)?.color }"
              :class="{ 'rt-dot--tick': !n.hasEvent, 'rt-dot--ask': n.pending || candidates.has(n.id), 'rt-dot--unapproved': steps[i].unapproved,
                        'rt-dot--hit': n.id === hitId, 'rt-dot--new': fresh.has(n.id), 'rt-dim': dimmed.has(n.id) }"
              :data-step="n.id" :aria-label="ROUTE.stepTip(numbers[i], steps[i].event) + (steps[i].unapproved ? '。' + ROUTE.unapproved : '')"
              :title="candidates.has(n.id) ? ROUTE.rejoinTip : n.hasEvent ? ROUTE.multiHint : STEP.noEvent"
              @click="$emit('step', n.id, $event)" @focus="$emit('focus-step', n.id, $event)"><i></i></button>
      <button v-if="steps[i].mark" type="button" class="rt-q" :style="{ left: n.x + 'px', top: n.y - 27 + 'px' }" :title="ROUTE.markTip[steps[i].mark]"
              :aria-label="ROUTE.markTip[steps[i].mark]" @click="$emit('step', n.id, $event)">?</button>
      <span v-if="steps[i].thinking" class="rt-think" role="status" :style="{ left: n.x + 20 + 'px', top: n.y + 'px' }">{{ ROUTE.thinking }}<i></i><i></i><i></i></span>
      <div v-if="n.ask" class="rt-ask" :style="{ left: n.ask.x + 'px', top: n.ask.y + 'px' }">
        <span class="rt-ask__title">{{ ROUTE.ask }}</span>
        <button v-for="(o, k) in steps[i].options || []" :key="k" type="button" class="rt-ask__opt" @click="$emit('option', { stepId: n.id, index: k })">{{ o }}</button>
      </div>
    </template>`,
};
