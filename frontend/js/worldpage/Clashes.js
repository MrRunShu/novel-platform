import { computed } from "vue";
import { useWorld } from "./context.js";
import { BLENDING, PAGE } from "./labels.js";

// 融合以后对不上的地方：AI 列出来，作者一条条定；定了还能重选。
export default {
  setup() {
    const { book, actions, attempt, busyRef } = useWorld();
    const clashes = computed(() => book.value.world.blueprint.clashes);
    const left = computed(() => clashes.value.filter((c) => !c.answer).length);
    const decide = (c, key) => attempt("clash:" + c.id, () => actions.decideClash(c.id, key));
    const answerOf = (c) => c.options.find((o) => o.key === c.answer).text;
    return { book, clashes, left, decide, answerOf, busyRef, BLENDING, PAGE };
  },
  template: `
    <div class="wp-libh"><b>{{ BLENDING.clashes }}</b><span>{{ clashes.length ? BLENDING.clashCount(clashes.length, left) : BLENDING.noClash }}</span></div>
    <div v-for="c in clashes" :key="c.id" class="wt-clash" :class="{ 'wt-settled': c.answer }"><div>{{ c.text }}</div>
      <div class="wt-line"><template v-if="c.answer"><b>{{ BLENDING.settled(answerOf(c)) }}</b><button v-if="!book.world.has_written" type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busyRef" @click="decide(c, '')">{{ BLENDING.again }}</button></template>
        <button v-for="o in c.options" v-else :key="o.key" type="button" :disabled="busyRef || book.world.has_written" @click="decide(c, o.key)">{{ o.text }}</button></div></div>`,
};
