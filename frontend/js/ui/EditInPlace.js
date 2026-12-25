import { nextTick, onMounted, ref } from "vue";
import { COMMON } from "../labels/base.js";

// 原地改字：点一下文字变成输入框。回车保存，Esc 取消，输入法选字时的回车不算。
// 两种收尾办法：默认「失焦就存」；buttons 为真时出「保存」「取消」两个按钮，失焦不存（侧栏、书架、总览、线库的改名）。
// save 是 (新文字) => Promise：抛错就留在输入框里，把原因写在下面，打的字不丢。
// 默认插槽是平时显示的样子（不给就显示文字本身）。startOpen：一出现就是输入框，改完或取消发 close（侧栏那种点菜单才改的）。
export default {
  props: {
    value: { type: String, default: "" },
    label: { type: String, required: true },
    placeholder: { type: String, default: "" },
    save: { type: Function, required: true },
    multiline: Boolean,
    buttons: Boolean,
    startOpen: Boolean,
    max: { type: Number, default: 0 },
    work: Boolean, // 作品里的名字：输入框用宋体
  },
  emits: ["close"],
  setup(props, { emit }) {
    const editing = ref(false);
    const draft = ref("");
    const error = ref("");
    const busy = ref(false);
    const input = ref(null);
    async function start() {
      draft.value = props.value;
      error.value = "";
      editing.value = true;
      await nextTick();
      input.value?.focus();
      input.value?.select();
    }
    function stop() {
      editing.value = false;
      emit("close");
    }
    // 保存成功后输入框消失会再触发一次失焦：editing 已经是假，不存第二次
    async function commit() {
      if (!editing.value || busy.value) return;
      const text = draft.value.trim();
      if (text === props.value) return stop();
      busy.value = true;
      try {
        await props.save(text);
        stop();
      } catch (e) {
        error.value = e?.message || String(e);
      } finally {
        busy.value = false;
      }
    }
    function onKey(e) {
      if (e.isComposing) return; // 输入法选字时的回车、Esc 都是给输入法的
      if (e.key === "Escape") {
        e.preventDefault(); // 只取消这次改字，别把外面的对话框一起关了
        e.stopPropagation();
        stop();
      } else if (e.key === "Enter" && !(props.multiline && e.shiftKey)) {
        e.preventDefault();
        commit();
      }
    }
    onMounted(() => props.startOpen && start());
    return { editing, draft, error, busy, input, start, commit, cancel: stop, onKey, COMMON };
  },
  template: `
    <span v-if="editing" class="ui-edit">
      <textarea v-if="multiline" ref="input" v-model="draft" class="ui-in ui-in--s" :class="{ 'ui-in--work': work }" rows="3" :maxlength="max || null"
                :placeholder="placeholder" :aria-label="label" :disabled="busy" @keydown="onKey" @blur="!buttons && commit()"></textarea>
      <input v-else ref="input" v-model="draft" class="ui-in ui-in--s" :class="{ 'ui-in--work': work }" type="text" :maxlength="max || null"
             :placeholder="placeholder" :aria-label="label" :disabled="busy" @keydown="onKey" @blur="!buttons && commit()">
      <span v-if="buttons" class="ui-edit__row">
        <button type="button" class="ui-lk ui-lk--s" :disabled="busy" @click="commit">{{ COMMON.save }}</button>
        <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busy" @click="cancel">{{ COMMON.cancel }}</button>
      </span>
      <span v-if="error" class="ui-edit__err" role="alert">{{ error }}</span>
    </span>
    <button v-else type="button" class="ui-edit__view" :aria-label="label" @click="start"><slot>{{ value || placeholder }}</slot></button>`,
};
