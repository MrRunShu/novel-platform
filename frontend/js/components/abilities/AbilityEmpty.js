import { onMounted, ref } from "vue";
import { ABILITIES } from "../../labels.js";

// 这一层还没有任何项时占满整块的引导卡：一个大输入框，回车或点"添加"，可以一次粘贴多行；"让 AI 搭"只是把话递给聊天。
export default {
  props: {
    title: { type: String, required: true },
    holder: { type: String, default: "" },
    examples: { type: Array, default: () => [] },
  },
  emits: ["add", "ask-ai"],
  setup(props, { emit }) {
    const name = ref("");
    const input = ref(null);
    onMounted(() => input.value?.focus());
    const lines = (text) => text.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
    function submit() {
      const names = lines(name.value);
      if (!names.length) return;
      name.value = "";
      emit("add", names);
    }
    function paste(e) {
      const text = e.clipboardData?.getData("text") ?? "";
      if (!/\r?\n/.test(text.trim())) return; // 单行照常粘进输入框
      e.preventDefault();
      emit("add", lines(text));
    }
    return { L: ABILITIES.empty, name, input, submit, paste };
  },
  template: `
    <div class="abil-empty">
      <span class="abil-empty__title">{{ title }}</span>
      <form class="abil-empty__form" @submit.prevent="submit">
        <input ref="input" v-model="name" type="text" class="abil-empty__input" :aria-label="L.name" :placeholder="holder" @paste="paste">
        <button type="submit" class="abil-empty__ok">{{ L.add }}</button>
      </form>
      <span v-if="examples.length" class="abil-empty__ex"><span class="abil-empty__faint">{{ L.pick }}</span><button v-for="x in examples" :key="x" type="button" class="abil-empty__chip" @click="name = x; input.focus()">{{ x }}</button></span>
      <span class="abil-empty__hint">{{ L.hint }}</span>
      <span class="abil-empty__ai"><span class="abil-empty__faint">{{ L.askAiLead }}</span><button type="button" class="abil-ai" @click="$emit('ask-ai')">{{ L.askAi }}</button></span>
    </div>`,
};
