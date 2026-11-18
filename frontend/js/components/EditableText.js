import { nextTick, ref } from "vue";
import { autoGrow } from "../autogrow.js";
import { errorText } from "../api.js";

// 点一下进入编辑的多行文本格（聚焦页里所有可改的文字）：平时是一段文字（空的时候是灰色提示），
// 点开变成文本框，"保存"存、"取消"或 Esc 放弃，Ctrl/⌘+Enter 也能保存。
// save 抛错就留在文本框里并显示原因；readonly 时只显示，不能点。
export default {
  directives: { autoGrow },
  props: {
    value: { type: String, default: "" },
    label: { type: String, required: true }, // 无障碍名："本章任务"
    save: { type: Function, required: true }, // (text) => Promise
    max: { type: Number, default: 500 },
    placeholder: { type: String, default: "还没填，点这里写" },
    readonly: Boolean,
  },
  setup(props) {
    const editing = ref(false);
    const draft = ref("");
    const busy = ref(false);
    const error = ref("");
    const input = ref(null);

    async function start() {
      draft.value = props.value;
      error.value = "";
      editing.value = true;
      await nextTick();
      input.value?.focus();
    }
    const cancel = () => (editing.value = false);
    async function commit() {
      if (busy.value) return;
      if (draft.value === props.value) return cancel();
      busy.value = true;
      error.value = "";
      try {
        await props.save(draft.value.trim());
        editing.value = false;
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    return { editing, draft, busy, error, input, start, cancel, commit };
  },
  template: `
    <div class="etext">
      <form v-if="editing" class="etext__edit" @submit.prevent="commit" @keydown.esc.stop="cancel">
        <textarea ref="input" v-model="draft" v-auto-grow class="etext__input" rows="2" :maxlength="max" :aria-label="label"
                  @keydown.enter.ctrl.prevent="commit" @keydown.enter.meta.prevent="commit"></textarea>
        <div class="etext__foot">
          <span class="etext__count">{{ draft.length }} / {{ max }}</span>
          <span v-if="error" class="form-error" role="alert">{{ error }}</span>
          <button type="button" class="soft-btn" :disabled="busy" @click="cancel">取消</button>
          <button type="submit" class="soft-btn soft-btn--deep" :disabled="busy">保存</button>
        </div>
      </form>
      <div v-else-if="readonly" class="etext__view etext__view--ro" :class="{ 'etext__view--empty': !value }">{{ value || '（空）' }}</div>
      <button v-else type="button" class="etext__view lit" :class="{ 'etext__view--empty': !value }" :aria-label="'修改' + label" title="点一下修改" @click="start">{{ value || placeholder }}</button>
    </div>`,
};
