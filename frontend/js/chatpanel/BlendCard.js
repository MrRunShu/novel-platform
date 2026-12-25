import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { bandsOf } from "../worldtemplates/blend.js";
import { BLEND } from "../worldtemplates/labels.js";
import { MIX } from "./labels.js";
import Lines from "./Lines.js";
import { usePanel } from "./panelContext.js";

// 融合方案好了，等作者看：card.blend 和世界观页「蓝本 · 融合」里的是同一份。每一类怎么来去左边看。
// 回答：采纳 { key: "yes" }｜不要了 { key: "no" }｜补一句话重来 { key: "own", text }
export default {
  components: { Lines },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const rows = computed(() => bandsOf(props.card.blend).map((b) => ({ label: b.title, text: b.parts.map((p) => p.name).join("、") })));
    const redo = (e) => !e?.isComposing && !props.busy && props.draft.own.trim() && emit("answer", { key: "own", text: props.draft.own.trim() });
    return { rows, redo, go: usePanel().go, BLEND, COMMON, MIX };
  },
  template: `
    <div class="ch-leaf__body">
      <div class="ch-leaf__text">{{ card.blend.plan.world }}</div>
      <Lines :rows="rows" />
      <button type="button" class="ch-opt" :disabled="busy" @click="$emit('answer', { key: 'yes' })"><span>{{ busy ? COMMON.busy : BLEND.adopt }}</span><span class="ch-opt__effect">{{ MIX.adoptHint }}</span></button>
      <div class="ch-fill"><input v-model="draft.own" type="text" class="ui-in" :placeholder="BLEND.redoHint" :aria-label="BLEND.redoHint" :disabled="busy" @keydown.enter="redo">
        <button type="button" class="ui-b2" :disabled="busy || !draft.own.trim()" @click="redo()">{{ BLEND.redo }}</button></div>
      <div class="ch-back"><button type="button" class="ui-lk ui-lk--s" @click="go('blend:')">{{ MIX.see }}</button><button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busy" @click="$emit('answer', { key: 'no' })">{{ BLEND.drop }}</button></div>
    </div>`,
};
