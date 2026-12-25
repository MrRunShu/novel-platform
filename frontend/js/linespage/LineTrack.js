import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { COMMON, STEP } from "../labels/base.js";
import { Glyph, ResultMark, refOf } from "../ui/index.js";
import StepPanel from "./StepPanel.js";
import { CHAPTERS, TRACK, lineStatus, relationShort } from "./labels.js";
import { MAP, centerOffset, clampOffset, layoutLine, layoutOverview, maxOffset, pageStep, relationStub, zonePad } from "./layout.js";
import { relationsAt } from "./model.js";

const px = (n) => n.toFixed(1) + "px";

// 一条线的剧情走向：标题行、说明、放不下时的整条线小图、大图、选中一步时右边的面板。
// 一打开停在最末尾（最新）；选了一步就把它挪到正中。位置算法全在 layout.js。
export default {
  components: { Glyph, ResultMark, StepPanel },
  props: {
    line: { type: Object, required: true },
    lines: { type: Array, required: true },
    cards: { type: Array, required: true },
    stepId: { type: String, default: "" },
    perform: { type: Function, required: true },
  },
  emits: ["update:stepId", "go"],
  setup(props, { emit }) {
    const view = ref(null);
    const viewWidth = ref(0);
    const offset = ref(Infinity); // 还没横移过＝停在最末尾；显示时会夹进范围
    const legend = ref(false);
    const nameOf = (id) => props.lines.find((l) => l.id === id);
    const cardOf = (id) => props.cards.find((c) => c.id === id);
    const relations = (step) => relationsAt(step, props.line.id).map((r) => ({ ...r, line: nameOf(r.line_id) })).filter((r) => r.line);
    const map = computed(() => layoutLine(props.line.stat, { closed: props.line.closed, relationCount: (s) => relations(s).length }));
    const at = computed(() => clampOffset(map.value, viewWidth.value, offset.value));
    const canPan = computed(() => maxOffset(map.value, viewWidth.value) > 0);
    const overview = computed(() => (map.value.nodes.length && viewWidth.value && map.value.width > viewWidth.value + 40 ? layoutOverview(map.value) : null));
    const selected = computed(() => map.value.nodes.find((n) => n.step.id === props.stepId) || null);
    const stubs = computed(() => map.value.nodes.flatMap((n) => relations(n.step).map((r, i) => ({ d: relationStub(n, r, i), color: r.line.color }))));
    const zoneNames = computed(() =>
      map.value.zones.map((z) => {
        const card = cardOf(z.cardId);
        return { ...z, name: card?.name || card?.premise || TRACK.unknownCard, sub: z.width > 230 && card?.chapters ? CHAPTERS.of(card.chapters) : "" };
      }),
    );

    const pan = (dir) => (offset.value = clampOffset(map.value, viewWidth.value, at.value + dir * pageStep(viewWidth.value)));
    const center = (i) => (offset.value = centerOffset(map.value, viewWidth.value, i));
    const pick = (node) => emit("update:stepId", node.step.id === props.stepId ? "" : node.step.id);
    const move = (dir) => emit("update:stepId", map.value.nodes[selected.value.index + dir].step.id);
    const partText = (part) => (part.state === "part" ? TRACK.writtenTo(part.last) : part.state === "none" && !part.unplanned ? TRACK.unwritten : "");
    const tip = (n) => [COMMON.step(n.index + 1), CHAPTERS.of(n.step.chapters), n.step.event || STEP.noEvent].join(" · ");
    // 用键盘走到窗口外的圆点上，图跟着挪过去
    const onFocus = (n) => (n.x < at.value + 40 || n.x > at.value + viewWidth.value - 40) && center(n.index);

    let observer;
    onMounted(() => {
      viewWidth.value = view.value.clientWidth;
      if (selected.value) center(selected.value.index);
      observer = new ResizeObserver(([entry]) => {
        if (entry.contentRect.width === viewWidth.value) return;
        viewWidth.value = entry.contentRect.width;
        if (selected.value) center(selected.value.index); // 右边面板一开，窗口变窄，选中的那一步还要在正中
      });
      observer.observe(view.value);
    });
    onBeforeUnmount(() => observer.disconnect());
    watch(() => props.stepId, () => selected.value && center(selected.value.index), { flush: "post" });
    return { view, viewWidth, legend, map, at, canPan, overview, selected, stubs, zoneNames, relations, cardOf, maxOffset, pan, center, pick, move, partText, tip, onFocus, zonePad, lineStatus, relationShort, refOf, px, CHAPTERS, MAP, TRACK, STEP, COMMON };
  },
  template: `
    <section class="lp-track" :aria-label="TRACK.title">
      <div class="lp-track__head">
        <span class="ui-kick">{{ TRACK.title }}</span><span v-if="map.nodes.length" class="ui-pm">{{ TRACK.meta(map.nodes.length, new Set(map.zones.map((z) => z.cardId)).size) }}</span>
        <button type="button" class="lp-legendbtn" :class="{ 'lp-legendbtn--on': legend }" :aria-expanded="legend" @click="legend = !legend">{{ COMMON.legend }}</button>
        <span class="ui-sp"></span>
        <template v-if="canPan">
          <button type="button" class="ui-icon ui-icon--s" :disabled="at <= 0" :aria-label="TRACK.earlier" :title="TRACK.earlier" @click="pan(-1)"><Glyph name="left" :size="12" /></button>
          <button type="button" class="ui-icon ui-icon--s" :disabled="at >= maxOffset(map, viewWidth)" :aria-label="TRACK.later" :title="TRACK.later" @click="pan(1)"><Glyph name="right" :size="12" /></button>
        </template>
      </div>
      <div v-if="legend" class="lp-legend">
        <div><i class="lp-dot"></i>{{ TRACK.legendRows.dot }}</div>
        <div><svg width="26" height="14" viewBox="0 0 26 14" aria-hidden="true"><path d="M1 11C9 11 15 3 25 3" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" /></svg>{{ TRACK.legendRows.road }}</div>
        <div><ResultMark kind="ok" />{{ TRACK.legendRows.ok }}</div>
        <div><ResultMark kind="bad" />{{ TRACK.legendRows.bad }}</div>
        <div><i class="lp-dot lp-dot--hollow"></i>{{ TRACK.legendRows.hollow }}</div>
        <div><i class="lp-air lp-legend__air"></i>{{ TRACK.legendRows.dots }}</div>
        <div><i class="lp-end lp-legend__end"></i>{{ TRACK.legendRows.end }}</div>
      </div>
      <div v-if="overview" class="lp-over" role="group" :aria-label="TRACK.overview">
        <svg viewBox="0 0 1000 40" preserveAspectRatio="none" aria-hidden="true"><path :d="overview.d" vector-effect="non-scaling-stroke" /></svg>
        <i class="lp-over__window" :style="{ left: (at / map.width) * 100 + '%', width: (Math.min(viewWidth, map.width) / map.width) * 100 + '%' }"></i>
        <template v-for="m in overview.marks" :key="m.index">
          <i class="lp-over__dot" :class="{ 'lp-over__dot--hollow': m.hollow, 'lp-over__dot--on': selected?.index === m.index }" :style="{ left: m.left + '%', top: m.top + 'px' }"></i>
          <button type="button" class="lp-over__hit" :style="{ left: m.hitLeft + '%', width: m.hitWidth + '%' }" :title="tip(map.nodes[m.index])" :aria-label="tip(map.nodes[m.index])" @click="center(m.index)"></button>
        </template>
        <span class="lp-over__edge">{{ CHAPTERS.of(map.nodes[0].step.chapters) }}</span><span class="lp-over__edge lp-over__edge--end">{{ CHAPTERS.of(map.nodes.at(-1).step.chapters) }}</span>
      </div>
      <div class="lp-track__body">
        <div ref="view" class="lp-view" :class="{ 'lp-view--more-left': at > 0, 'lp-view--more-right': at < maxOffset(map, viewWidth) }">
          <div v-if="!map.nodes.length" class="lp-none">{{ TRACK.empty }}</div>
          <div v-else class="lp-map" :style="{ width: map.width + 'px', transform: 'translateX(' + -at + 'px)' }">
            <div v-for="(z, i) in zoneNames" :key="i" class="lp-zone" :class="{ 'lp-zone--alt': i % 2 }" :style="{ left: z.x + 'px', width: z.width + 'px', paddingLeft: zonePad(z, map, at) + 'px' }">
              <button type="button" class="lp-zone__name" :disabled="!cardOf(z.cardId)" :title="z.name" @click="$emit('go', refOf('card', z.cardId))"><span class="ui-one">{{ z.name }}</span>
                <span class="ui-pm">{{ z.sub }}</span></button></div>
            <svg class="lp-roads" :width="map.width" :height="MAP.height" aria-hidden="true">
              <path v-for="(s, i) in stubs" :key="'s' + i" class="lp-stub" :d="s.d" :style="{ stroke: s.color }" />
              <path v-for="r in map.roads" :key="r.id" class="lp-road" :class="{ 'lp-road--planned': r.planned }" :d="r.d" />
            </svg>
            <template v-for="(d, i) in map.dots" :key="'d' + i"><i class="lp-air" :style="{ left: d.x + 'px', top: px(d.y), width: d.width + 'px' }"></i>
              <span v-if="d.chapters" class="lp-gap" :style="{ left: d.labelX + 'px', top: px(d.y + 8) }">{{ TRACK.gap(d.chapters) }}</span></template>
            <template v-for="n in map.nodes" :key="n.step.id">
              <div class="lp-above" :style="{ left: n.x + 'px', bottom: px(n.labelBottom) }">
                <span class="lp-above__when">{{ CHAPTERS.of(n.step.chapters) }}<b v-if="partText(n.part)">{{ partText(n.part) }}</b></span>
                <span class="lp-above__event" :title="n.step.event || null">{{ n.step.event || STEP.noEvent }}</span></div>
              <button type="button" class="lp-node" :class="{ 'lp-node--on': n === selected }" :style="{ left: n.x + 'px', top: px(n.y) }" :aria-pressed="n === selected" :aria-label="tip(n)" :title="tip(n)"
                      @click="pick(n)" @focus="onFocus(n)"><i class="lp-dot" :class="{ 'lp-dot--hollow': n.part.state === 'none' }"></i></button>
              <div class="lp-below" :style="{ left: n.x + 20 + 'px', top: px(n.below) }">
                <span v-if="n.step.choice" class="lp-below__row" :title="n.step.choice"><Glyph name="bent" :size="16" class="lp-below__bent" /><span class="lp-below__text">{{ n.step.choice }}</span></span>
                <span v-if="n.step.result" class="lp-below__row" :title="n.step.result.text"><ResultMark :kind="n.step.result.ok ? 'ok' : 'bad'" /><span class="lp-below__text">{{ n.step.result.text }}</span></span>
                <span v-for="(r, i) in relations(n.step).slice(0, 2)" :key="i" class="lp-below__row lp-rel"><i class="lp-sw" :style="{ background: r.line.color }"></i>
                  <span class="lp-below__text lp-below__text--one">{{ relationShort(r, r.line.name) }}</span></span>
              </div>
            </template>
            <template v-if="line.closed"><i class="lp-end" :style="{ left: map.end.x + 'px', top: px(map.end.y) }"></i>
              <span class="lp-endtext" :style="{ left: map.end.x + 16 + 'px', top: px(map.end.y - 9) }">{{ TRACK.ended }}</span></template>
            <span v-else class="lp-now" :style="{ left: map.end.x + map.end.dots + 12 + 'px', top: px(map.end.y - 19) }"><b>{{ TRACK.open }}</b><span>{{ lineStatus(line.stat).main }}</span></span>
          </div>
        </div>
        <StepPanel v-if="selected" :key="selected.step.id" :line="line" :lines="lines" :node="selected" :count="map.nodes.length" :card="cardOf(selected.step.card_id)"
                   :relations="relations(selected.step)" :part-text="partText(selected.part)" :perform="perform"
                   @close="$emit('update:stepId', '')" @move="move" @open-step="$emit('go', refOf('step', selected.step.id))" />
      </div>
    </section>`,
};
