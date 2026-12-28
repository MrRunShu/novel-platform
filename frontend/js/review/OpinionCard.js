import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { usePanel } from "../chatpanel/panelContext.js";
import { REVIEW } from "./labels.js";
import { needsCard } from "./model.js";
import OpinionBody from "./OpinionBody.js";

// 聊天栏里「等你动手」的一张：审出来的一条意见。和审核页签里那一条是同一件、同一种回答；能写一句让 AI 改这一条。
// 输入、抛出的和 chatpanel/cards.js 里别的卡一样。more 是「下一件」，不是回答，放在左边。
export default {
  components: { OpinionBody },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const waits = (key) => !!props.card.doing && needsCard(props.card, key);
    const off = (key) => props.busy || !!props.card.busy || waits(key);
    const held = computed(() => props.card.options.some((o) => waits(o.key)));
    const buttons = computed(() => [...props.card.options].reverse()); // 要紧的那个在最右边，和别的卡一样
    const revise = () => emit("answer", { key: "revise", text: props.draft.own.trim() });
    return { off, held, REVIEW, buttons, revise, go: usePanel().go, COMMON };
  },
  template: `
    <OpinionBody :item="card" :failure="card.failure" open :sending="busy" v-model="draft.own" @submit="revise" @go="go" />
    <p v-if="held" class="rv-wait" role="status">{{ REVIEW.hold(card.doing) }}</p>
    <div class="ch-acts">
      <template v-if="card.more?.length"><button v-for="m in card.more" :key="m.key" type="button" class="ui-lk ui-lk--s ch-acts__left" :disabled="busy" @click="$emit('answer', { key: m.key })">{{ m.text }}</button></template>
      <button v-else-if="card.link" type="button" class="ui-lk ui-lk--s ch-acts__left" @click="go(card.link)">{{ COMMON.see }}</button>
      <div class="rv-acts">
        <button v-for="(o, i) in buttons" :key="o.key" type="button" :class="i === buttons.length - 1 && o.key !== 'ignore' ? 'ui-b1' : 'ui-b2'" :title="o.effect || null" :disabled="off(o.key)" @click="$emit('answer', { key: o.key })">{{ o.text }}</button>
      </div>
    </div>`,
};
