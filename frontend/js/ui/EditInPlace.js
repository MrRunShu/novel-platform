import { computed, nextTick, onMounted, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { useDraft } from "./drafts.js";

// 原地改字：点一下文字变成输入框。回车保存，Esc 取消，输入法选字时的回车不算。
// 两种收尾办法：默认「失焦就存」；buttons 为真时出「保存」「取消」两个按钮，失焦不存。
// keep 说的是哪个东西的哪一格（card:c1/name）：没存的字按它留着，换到别的东西再回来还在。
// save 是 (新文字, 开始改时的原文) => Promise：抛错就留在输入框里，把原因写在下面，打的字不丢。
// 平时的样子：默认插槽（点哪都能改），或者 view 插槽（自己放按钮，点了调 edit）。
// startOpen：一出现就是输入框，改完或取消发 close（侧栏那种点菜单才改的）。
export default {
  inheritAttrs: false,
  props: {
    keep: { type: String, required: true },
    value: { type: String, default: "" },
    label: { type: String, required: true },
    placeholder: { type: String, default: "" },
    save: { type: Function, required: true },
    multiline: Boolean,
    buttons: Boolean,
    startOpen: Boolean,
    required: Boolean, // 不能存成空的
    max: { type: Number, default: 0 },
    work: Boolean, // 作品里的名字：输入框用宋体
  },
  emits: ["close"],
  setup(props, { emit }) {
    const { draft, open, drop, save } = useDraft(() => props.keep, () => props.value);
    const input = ref(null);
    const need = computed(() => COMMON.missing(props.required && !draft.value?.now.trim() && props.label));
    async function edit() {
      open();
      await nextTick();
      input.value?.focus();
      input.value?.select();
    }
    function cancel() {
      drop();
      emit("close");
    }
    // 保存成功后输入框消失会再触发一次失焦：那时已经没有草稿，不存第二次
    async function commit() {
      if (!draft.value || draft.value.busy || need.value) return;
      const text = draft.value.now.trim();
      if (text === props.value) return cancel();
      const store = props.save; // 等的时候可能已经换成别的东西
      const before = JSON.parse(draft.value.from);
      if (await save(() => store(text, before))) emit("close");
    }
    function onKey(e) {
      if (e.isComposing) return; // 输入法选字时的回车、Esc 都是给输入法的
      if (e.key === "Escape") {
        e.preventDefault(); // 只取消这次改字，别把外面的对话框一起关了
        e.stopPropagation();
        cancel();
      } else if (e.key === "Enter" && !(props.multiline && e.shiftKey)) {
        e.preventDefault();
        commit();
      }
    }
    onMounted(() => props.startOpen && edit());
    return { draft, input, need, edit, commit, cancel, onKey, COMMON };
  },
  template: `
    <span v-if="draft" class="ui-edit" :class="{ 'ui-edit--line': buttons && !multiline }" v-bind="$attrs">
      <component :is="multiline ? 'textarea' : 'input'" ref="input" :value="draft.now" class="ui-in ui-in--s" :class="{ 'ui-in--work': work }"
                 :type="multiline ? null : 'text'" :rows="multiline ? 3 : null" :maxlength="max || null" :placeholder="placeholder" :aria-label="label"
                 :disabled="draft.busy" @input="draft.now = $event.target.value" @keydown="onKey" @blur="!buttons && commit()" />
      <span v-if="buttons" class="ui-edit__row">
        <button type="button" class="ui-lk ui-lk--s" :disabled="draft.busy || !!need" @click="commit">{{ COMMON.save }}</button>
        <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="draft.busy" @click="cancel">{{ COMMON.cancel }}</button>
      </span>
      <span v-if="draft.error || need" class="ui-edit__err" :role="draft.error ? 'alert' : null">{{ need || draft.error }}</span>
    </span>
    <slot v-else-if="$slots.view" name="view" :edit="edit" />
    <button v-else type="button" class="ui-edit__view" v-bind="$attrs" :aria-label="label" @click="edit"><slot>{{ value || placeholder }}</slot></button>`,
};
