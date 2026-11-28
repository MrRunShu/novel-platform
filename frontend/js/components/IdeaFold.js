import { nextTick, ref } from "vue";
import { WRITE_IDEA } from "../labels.js";
import { IDEA_MAX } from "../nodes.js";

// 写章时"对这一章的要求"的收起入口（重写、接着写用）：平时一行小字，点开才出一个单行输入框。
// 内容由上层用 v-model 持有，随写章请求交出去；"写下一章"那条路径仍用 WriteIdea 的整行表单。
export default {
  props: { modelValue: { type: String, default: "" } },
  emits: ["update:modelValue"],
  setup(props, { emit }) {
    const open = ref(false);
    const input = ref(null);
    async function show() {
      open.value = true;
      await nextTick();
      input.value?.focus();
    }
    function hide() {
      emit("update:modelValue", "");
      open.value = false;
    }
    return { L: WRITE_IDEA, IDEA_MAX, open, input, show, hide };
  },
  template: `
    <span class="idea-fold" @keydown.esc="hide">
      <button v-if="!open && !modelValue" type="button" class="idea-fold__open" @click="show">{{ L.fold }}</button>
      <template v-else>
        <input ref="input" :value="modelValue" class="field-input idea-fold__input" type="text" :maxlength="IDEA_MAX" :placeholder="L.holder" :aria-label="L.fold" @input="$emit('update:modelValue', $event.target.value)">
        <button type="button" class="idea-fold__close" :aria-label="L.close" @click="hide">×</button>
      </template>
    </span>`,
};
