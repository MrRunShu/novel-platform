import { nextTick, ref } from "vue";
import { errorText } from "../api.js";

// 点一下就地改名：默认插槽是平时显示的样子，Enter 或失焦保存，Esc 放弃。
// save 抛错就留在输入框里并在下面显示原因；空串是合法的（清除名字）。
export default {
  props: {
    value: { type: String, default: "" },
    placeholder: { type: String, default: "" },
    max: { type: Number, default: 30 },
    label: { type: String, required: true }, // 输入框的无障碍名（"卷名"）
    save: { type: Function, required: true }, // (name) => Promise
    dbl: { type: Boolean, default: false }, // 双击才进入改名（名字本身还要当链接或标题用时）
  },
  setup(props) {
    const editing = ref(false);
    const draft = ref("");
    const error = ref("");
    const input = ref(null);

    async function start() {
      draft.value = props.value;
      error.value = "";
      editing.value = true;
      await nextTick();
      input.value?.focus();
      input.value?.select();
    }
    // Enter 保存后输入框会消失并触发 blur：editing 已为 false 就不再保存第二次
    async function commit() {
      if (!editing.value) return;
      const name = draft.value.trim();
      if (name === props.value) {
        editing.value = false;
        return;
      }
      try {
        await props.save(name);
        editing.value = false;
      } catch (e) {
        error.value = errorText(e);
      }
    }
    const cancel = () => (editing.value = false);
    return { editing, draft, error, input, start, commit, cancel };
  },
  template: `
    <span class="inline-name">
      <input v-if="editing" ref="input" v-model="draft" class="inline-name__input" type="text" :maxlength="max" :placeholder="placeholder"
             :aria-label="label" @keydown.enter.prevent="commit" @keydown.esc="cancel" @blur="commit">
      <button v-else type="button" class="inline-name__btn lit" :title="dbl ? '双击改名' : '点一下改名'"
              @click="dbl || start()" @dblclick="start" @keydown.enter.prevent="start"><slot /></button>
      <span v-if="error" class="form-error inline-name__error" role="alert">{{ error }}</span>
    </span>`,
};
