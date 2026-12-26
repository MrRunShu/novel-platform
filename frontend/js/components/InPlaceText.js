import { nextTick, ref } from "vue";
import { autoGrow } from "../autogrow.js";
import { errorText } from "../api.js";
import { IN_PLACE } from "../labels.js";

// 双击原地改的一格文字（控制台的大字和终点）：改的时候字体、边距、位置和高度和平时一样（输入框和文字共用一个样式），
// 只多一圈绿色边框、白底和右上角的"正在修改"小标签；回车或点别处完成，Esc 放弃。
// save 抛错就留在编辑态并显示原因。
export default {
  directives: { autoGrow },
  props: {
    value: { type: String, default: "" },
    label: { type: String, required: true }, // 无障碍名
    placeholder: { type: String, default: "" },
    save: { type: Function, required: true }, // (text) => Promise
    max: { type: Number, default: 500 },
  },
  setup(props) {
    const editing = ref(false);
    const draft = ref("");
    const error = ref("");
    const input = ref(null);
    let busy = false;

    async function start() {
      draft.value = props.value;
      error.value = "";
      editing.value = true;
      await nextTick();
      input.value?.focus();
    }
    // 编辑态一旦结束，输入框被移走时的 blur 不能再触发一次完成
    function commit() {
      if (!editing.value || busy) return;
      const text = draft.value.trim();
      if (text === props.value) return void (editing.value = false);
      busy = true;
      props.save(text).then(
        () => (editing.value = false),
        (e) => (error.value = errorText(e)),
      ).finally(() => (busy = false));
    }
    const cancel = () => (editing.value = false);
    return { editing, draft, error, input, start, commit, cancel, IN_PLACE };
  },
  template: `
    <div class="inplace" :class="{ 'inplace--editing': editing }">
      <textarea v-if="editing" ref="input" v-model="draft" v-auto-grow class="inplace__text" rows="1" :maxlength="max" :aria-label="label"
                @keydown.enter.exact.prevent="commit" @keydown.esc.stop.prevent="cancel" @blur="commit" @dblclick.stop></textarea>
      <p v-else class="inplace__text" :class="{ 'inplace__text--empty': !value }" tabindex="0" :title="IN_PLACE.editHint" :aria-label="label"
         @dblclick.stop="start" @keydown.enter.self.prevent="start">{{ value || placeholder }}</p>
      <span v-if="editing" class="inplace__tag" aria-hidden="true">{{ IN_PLACE.editTag }}</span>
      <p v-if="error" class="form-error inplace__error" role="alert">{{ error }}</p>
    </div>`,
};
