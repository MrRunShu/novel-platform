import { nextTick, ref } from "vue";
import Icon from "./Icon.js";
import { errorText } from "../api.js";

// 可改名的标题（书名、卷名、书卡标题共用）：默认插槽是平时显示的样子，后面常驻一个铅笔；
// 单击铅笔或双击标题进入编辑，Enter 保存、Esc 放弃。
// save 抛错就留在输入框里并在下面显示原因；空串默认是合法的（清除名字）。
// validate 是可选的检查：(去掉首尾空白后的名字) => 不合格的原因，合格返回空串；不合格就显示原因、不调 save。
export default {
  components: { Icon },
  props: {
    value: { type: String, default: "" },
    placeholder: { type: String, default: "" },
    max: { type: Number, default: 30 },
    label: { type: String, required: true }, // "书名"、"卷名"：输入框和铅笔的无障碍名
    save: { type: Function, required: true }, // (name) => Promise
    validate: { type: Function, default: null },
  },
  emits: ["editing"],
  setup(props, { emit }) {
    const editing = ref(false);
    const draft = ref("");
    const error = ref("");
    const input = ref(null);

    async function start() {
      draft.value = props.value;
      error.value = "";
      editing.value = true;
      emit("editing", true);
      await nextTick();
      input.value?.focus();
      input.value?.select();
    }
    const close = () => {
      editing.value = false;
      emit("editing", false);
    };
    // Enter 保存后输入框会消失并触发 blur：editing 已为 false 就不再保存第二次
    async function commit() {
      if (!editing.value) return;
      const name = draft.value.trim();
      if (name === props.value) return close();
      error.value = props.validate?.(name) ?? "";
      if (error.value) return;
      try {
        await props.save(name);
        close();
      } catch (e) {
        error.value = errorText(e);
      }
    }
    return { editing, draft, error, input, start, commit, cancel: close };
  },
  // 保存/取消按钮按下时不能让输入框先失焦：失焦会触发保存，"取消"就取消不了
  template: `
    <span class="inline-name">
      <span v-if="editing" class="inline-name__edit">
        <input ref="input" v-model="draft" class="inline-name__input" type="text" :maxlength="max" :placeholder="placeholder"
               :aria-label="label" @keydown.enter.prevent="commit" @keydown.esc="cancel" @blur="commit">
        <button type="button" class="soft-btn soft-btn--deep" @mousedown.prevent @click="commit">保存</button>
        <button type="button" class="soft-btn" @mousedown.prevent @click="cancel">取消</button>
      </span>
      <span v-else class="inline-name__view" title="点这里改名" @dblclick="start">
        <slot />
        <button type="button" class="inline-name__pen" :aria-label="'改' + label" title="改名" @click="start"><Icon name="pencil" :size="20" /></button>
      </span>
      <span v-if="error" class="form-error inline-name__error" role="alert">{{ error }}</span>
    </span>`,
};
