import { computed } from "vue";
import { SayBar } from "../ui/index.js";
import CardFoot from "./CardFoot.js";
import { isWanted, wantedOf } from "./fixes.js";
import { FIX, IDEA } from "./labels.js";
import { usePanel } from "./panelContext.js";

// 照意见改好了正文的几处，等他看：点一处，左边翻到那一段、就地看改前改后；不要的去掉勾。点「采用」才写进正文。
export default {
  components: { CardFoot, SayBar },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const { go } = usePanel();
    const locked = computed(() => props.busy || !!props.card.busy);
    const many = computed(() => new Set(props.card.edits.map((x) => x.chapter_id)).size > 1);
    const place = (x) => FIX.place(many.value ? x.no : 0, x.index + 1);
    const rows = computed(() => props.card.edits.map((x) => ({ ...x, on: isWanted(props.draft, x), where: place(x) })));
    const picks = computed(() => wantedOf(props.draft, props.card.edits));
    const stuck = computed(() => (props.card.stuck || []).map((x) => FIX.stuck(place(x), x.why.replace(/[。.]$/, ""))).join("；"));
    const said = computed(() => (props.card.opinions || []).map((x) => x.text).join("\n"));
    const toggle = (x) => (props.draft.off[x.id] = x.on);
    const see = (x) => go(`chapter:${x.chapter_id}`, { para: x.index });
    const yes = () => emit("answer", { key: "yes", picks: picks.value });
    const redo = () => emit("answer", { key: "redo", text: props.draft.own.trim() });
    return { locked, rows, picks, stuck, said, toggle, see, yes, redo, FIX, IDEA };
  },
  template: `
    <div class="ch-leaf__body">
      <div v-if="said" class="ch-told ui-serif">{{ said }}</div>
      <div v-for="x in rows" :key="x.id" class="ch-fix" :class="{ 'ch-fix--no': !x.on }" :data-fix="x.id">
        <button type="button" class="ch-ck" role="checkbox" :aria-checked="x.on" :aria-label="x.on ? FIX.refuse : FIX.want" :disabled="locked" @click="toggle(x)"><i aria-hidden="true"></i></button>
        <button type="button" class="ch-fix__see" @click="see(x)"><span>{{ x.why || FIX.unsaid }}</span><small>{{ x.where }} · {{ FIX.see }}</small></button></div>
      <div v-if="stuck" class="ch-say">{{ FIX.notDone(stuck) }}</div>
      <SayBar v-model="draft.own" :hint="FIX.again" :label="IDEA.opinion" :submit="FIX.submit" :busy="locked" @submit="redo" />
    </div>
    <CardFoot :card="card" :busy="locked" :no="FIX.none" :yes="FIX.take(picks.length)" :blocked="!picks.length" @more="$emit('answer', { key: $event })" @no="$emit('answer', { key: 'no' })" @yes="yes" />`,
};
