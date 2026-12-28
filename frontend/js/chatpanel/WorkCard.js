import { WORK } from "./labels.js";

// AI 正照他的话在做的一件：他说了什么、要做哪几处、各做到哪了，能停。做好以后，同一个地方换成等他看的那张卡。
// card：{ said 他的话, doing 这会儿在干什么, rows: [{ text, state: waiting｜doing｜done｜stuck }] }
export default {
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup: () => ({ WORK }),
  template: `
    <div class="ch-leaf__body">
      <div v-if="card.said" class="ch-told ui-serif">{{ card.said }}</div>
      <div v-for="(r, i) in card.rows" :key="i" class="ch-place" :data-state="r.state"><i aria-hidden="true"></i><span>{{ r.text }}</span><small>{{ WORK.state[r.state] }}</small></div>
      <div v-if="card.doing" class="ch-dots" role="status">{{ card.doing }}<i></i><i></i><i></i></div>
    </div>
    <div class="ch-acts"><span class="ui-sp"></span><button type="button" class="ui-b2" :disabled="busy" @click="$emit('answer', { key: 'stop' })">{{ busy ? WORK.stopping : WORK.stop }}</button></div>`,
};
