import { computed, onMounted, ref } from "vue";
import { ABILITIES } from "../../labels.js";

// "往下分"的小框：只问两件事——这一层叫什么；以及（不是体系下的第一层时）其他的上一层下面是不是也是这几项。
export default {
  props: {
    parentName: { type: String, required: true },
    upperName: { type: String, default: "" }, // 上一层的名字；空表示这是体系下的第一层，不用问共用
    upperShared: { type: Boolean, default: false }, // 上一层已经共用：这一层只能共用
  },
  emits: ["ok", "cancel"],
  setup(props, { emit }) {
    const L = ABILITIES.split;
    const name = ref("");
    const shared = ref(props.upperShared);
    const input = ref(null);
    onMounted(() => input.value?.focus());
    const asks = computed(() => !!props.upperName);
    const ready = computed(() => !!name.value.trim());
    const submit = () => ready.value && emit("ok", { name: name.value.trim(), shared: asks.value && shared.value });
    return { L, name, shared, input, asks, ready, submit };
  },
  template: `
    <form class="abil-split" @submit.prevent="submit" @keydown.esc="$emit('cancel')">
      <span class="abil-split__title">{{ L.title(parentName) }}</span>
      <span class="abil-split__row">
        <input ref="input" v-model="name" type="text" class="abil-split__input" maxlength="20" :aria-label="L.nameAria" :placeholder="L.holder">
        <span class="abil-split__faint">{{ L.pick }}</span>
        <button v-for="e in L.examples" :key="e" type="button" class="abil-split__chip" @click="name = e">{{ e }}</button>
      </span>
      <template v-if="asks">
        <span class="abil-split__ask">{{ L.ask(upperName) }}</span>
        <span class="abil-split__radios" role="radiogroup" :aria-label="L.ask(upperName)">
          <button type="button" role="radio" class="abil-split__radio" :class="{ 'abil-split__radio--on': !shared }" :aria-checked="!shared" :disabled="upperShared" @click="shared = false">{{ L.no }}</button>
          <button type="button" role="radio" class="abil-split__radio" :class="{ 'abil-split__radio--on': shared }" :aria-checked="shared" @click="shared = true">{{ L.yes }}</button>
        </span>
        <span class="abil-split__hint">{{ upperShared ? L.forced(upperName) : L.hint }}</span>
      </template>
      <span class="abil-split__foot">
        <button type="submit" class="abil-split__ok" :disabled="!ready">{{ L.ok }}</button>
        <button type="button" class="abil-split__cancel" @click="$emit('cancel')">{{ L.cancel }}</button>
      </span>
    </form>`,
};
