import { onMounted, ref, watch } from "vue";
import { errorText } from "../api.js";
import { autoGrow } from "../autogrow.js";

// 新增派系、新增人物共用：名字必填，描述可选（bodyPlaceholder 有值时才出现）。
// submit 抛错就在行内显示，成功后通知父级收起。
export default {
  directives: { autoGrow },
  props: {
    namePlaceholder: { type: String, required: true },
    bodyPlaceholder: { type: String, default: "" },
    submitLabel: { type: String, default: "新增" },
    submit: { type: Function, required: true }, // (name, body) => Promise
  },
  emits: ["done", "cancel"],
  setup(props, { emit }) {
    const name = ref("");
    const body = ref("");
    const busy = ref(false);
    const error = ref("");
    const input = ref(null);
    onMounted(() => input.value.focus());
    watch([name, body], () => (error.value = "")); // 改了内容，上一次的错误提示就过时了

    async function onSubmit() {
      if (!name.value.trim()) {
        error.value = "名字不能为空";
        return;
      }
      busy.value = true;
      error.value = "";
      try {
        await props.submit(name.value.trim(), body.value);
        emit("done");
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    return { name, body, busy, error, input, onSubmit };
  },
  template: `
    <form class="name-form" @submit.prevent="onSubmit" @keydown.esc="$emit('cancel')">
      <input ref="input" v-model="name" class="field-input" type="text" :placeholder="namePlaceholder" :aria-label="namePlaceholder" maxlength="30">
      <textarea v-if="bodyPlaceholder" v-model="body" v-auto-grow class="name-form__body" rows="3"
                :placeholder="bodyPlaceholder" aria-label="描述"></textarea>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      <div class="name-form__foot">
        <button type="button" class="soft-btn" @click="$emit('cancel')">取消</button>
        <button type="submit" class="soft-btn soft-btn--deep" :disabled="busy">{{ submitLabel }}</button>
      </div>
    </form>`,
};
