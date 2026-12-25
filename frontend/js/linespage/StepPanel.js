import { computed, ref } from "vue";
import { COMMON, STEP } from "../labels/base.js";
import { Glyph, LinePicker, ResultMark, useTask } from "../ui/index.js";
import { ACT, CHAPTERS, TRACK, relationShort } from "./labels.js";

const KINDS = ["hit", "join", "spawn"];

// 图上选中的一步：完整的变故、选择、结果，和能对它做的事。
// 别的线的步（step.from，靠「交汇」出现在这条图上）只能看和移除交汇。移到别的线一点就移，不再确认（聊天里能撤销）。
export default {
  components: { Glyph, LinePicker, ResultMark },
  props: {
    line: { type: Object, required: true },
    lines: { type: Array, required: true },
    node: { type: Object, required: true }, // layoutLine 的 nodes 里的一项
    count: { type: Number, required: true },
    card: { type: Object, default: null },
    relations: { type: Array, required: true }, // [{ kind, incoming, own, line }]
    partText: { type: String, default: "" }, // 未写｜写到第 N 章
    perform: { type: Function, required: true },
  },
  emits: ["close", "move", "open-step"],
  setup(props) {
    const asking = ref(""); // move | hit | join | spawn
    const { busy, error, run, clear } = useTask();
    const step = computed(() => props.node.step);
    const owner = computed(() => props.lines.find((l) => l.id === step.value.from) || null);
    const isLast = computed(() => props.node.index === props.count - 1);
    // 移动只列进行中的线；三种关联也列已完结的，已经有同一种关联的不再列
    const choices = computed(() => {
      const taken = props.relations.filter((r) => r.own && r.kind === asking.value).map((r) => r.line.id);
      return props.lines.filter((l) => l.id !== props.line.id && !taken.includes(l.id) && (asking.value !== "move" || !l.closed));
    });
    const ask = (kind) => {
      clear();
      asking.value = asking.value === kind ? "" : kind;
    };
    const act = async (action) => (await run(() => props.perform(action))) && (asking.value = "");
    const pick = (id) =>
      act(asking.value === "move" ? { type: "step-line", step_id: step.value.id, line_id: id } : { type: "relation-add", step_id: step.value.id, kind: asking.value, line_id: id });
    const spawn = (draft) => act({ type: "line-create", ...draft, spawn_from: step.value.id });
    // 交汇的步记在对方那条线的步上，移除时指回这条线
    const removeRelation = (r) => act({ type: "relation-remove", step_id: step.value.id, kind: r.kind, line_id: r.own ? r.line.id : props.line.id });
    return { asking, busy, error, step, owner, isLast, choices, ask, act, pick, spawn, removeRelation, relationShort, CHAPTERS, COMMON, KINDS, ACT, STEP, TRACK };
  },
  template: `
    <aside class="lp-step" :aria-label="COMMON.step(node.index + 1)" data-scroll="page">
      <div class="lp-step__head"><b>{{ COMMON.step(node.index + 1) }}</b><span class="ui-pm ui-one lp-step__when">{{ CHAPTERS.of(step.chapters) }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s" :disabled="node.index === 0" :aria-label="ACT.prev" :title="ACT.prev" @click="$emit('move', -1)"><Glyph name="left" :size="12" /></button>
        <button type="button" class="ui-icon ui-icon--s" :disabled="isLast" :aria-label="COMMON.nextStep" :title="COMMON.nextStep" @click="$emit('move', 1)"><Glyph name="right" :size="12" /></button>
        <button type="button" class="ui-icon ui-icon--s" :aria-label="COMMON.close" :title="COMMON.close" @click="$emit('close')"><Glyph name="close" :size="12" /></button></div>
      <template v-if="!asking">
        <span v-if="partText" class="ui-kd ui-kd--s lp-step__part">{{ partText }}</span>
        <button v-if="card" type="button" class="lp-step__card" :title="card.name || card.premise" @click="$emit('open-step')"><span class="ui-one">{{ card.name || card.premise }}</span><b>{{ ACT.goCard }}</b></button>
        <div class="lp-field"><span>{{ STEP.event }}</span><p>{{ step.event || STEP.noEvent }}</p></div>
        <div class="lp-field"><span>{{ STEP.choice }}</span><p v-if="step.choice">{{ step.choice }}</p><p v-else class="lp-field__none">{{ STEP.unpushed }}</p></div>
        <div class="lp-field"><span>{{ STEP.result }}</span>
          <p v-if="step.result"><span class="lp-field__mark"><ResultMark :kind="step.result.ok ? 'ok' : 'bad'" /><span>{{ step.result.text }}</span></span>
            <span v-if="step.result.extra" class="lp-field__mark"><ResultMark :kind="step.result.tone === 'bad' ? 'down' : 'up'" /><span>{{ step.result.extra }}<em>{{ STEP.extra }}</em></span></span></p>
          <p v-else class="lp-field__none">{{ STEP.unpushed }}</p></div>
        <div v-for="(r, i) in relations" :key="i" class="lp-step__rel"><i class="lp-sw" :style="{ background: r.line.color }"></i><span>{{ relationShort(r, r.line.name) }}</span>
          <button v-if="r.own || r.kind === 'hit'" type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busy" @click="removeRelation(r)">{{ COMMON.takeOut }}</button></div>
      </template>
      <p v-if="owner" class="lp-step__owner">{{ ACT.belongs(owner.name) }}</p>
      <div v-else class="lp-step__acts">
        <div class="lp-chips">
          <button type="button" class="lp-chip lp-chip--s" :class="{ 'lp-chip--on': asking === 'move' }" :disabled="busy" @click="ask('move')">{{ ACT.move }}</button>
          <button type="button" class="lp-chip lp-chip--s" :disabled="busy" @click="act({ type: 'step-line', step_id: step.id, line_id: null })">{{ ACT.moveOut }}</button>
          <button v-if="isLast && !line.closed" type="button" class="lp-chip lp-chip--s" :disabled="busy" @click="act({ type: 'line-close', id: line.id, step_id: step.id })">{{ TRACK.ended }}</button>
        </div>
        <div class="lp-chips"><span class="lp-chips__label">{{ ACT.relate }}</span>
          <button v-for="k in KINDS" :key="k" type="button" class="lp-chip lp-chip--s" :class="{ 'lp-chip--on': asking === k }" :title="ACT.tips[k]" :disabled="busy" @click="ask(k)">{{ ACT.kinds[k] }}</button></div>
      </div>
      <span v-if="error" class="fm-warn" role="alert">{{ error }}</span>
      <div v-if="asking" class="lp-pick" role="group" :aria-label="ACT.ask[asking]"><span class="lp-pick__ask">{{ ACT.ask[asking] }}</span>
        <LinePicker :key="asking" :lines="choices" :allow-new="asking === 'spawn'" :busy="busy" @pick="pick" @create="spawn" />
        <button type="button" class="ui-lk ui-lk--s ui-lk--gray lp-pick__no" :disabled="busy" @click="asking = ''">{{ COMMON.cancel }}</button></div>
    </aside>`,
};
