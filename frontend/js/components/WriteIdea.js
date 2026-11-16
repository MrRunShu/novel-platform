import { onMounted, ref } from "vue";

// "写下一章"前很小的一问：本章要求（可不填）。回车或点"开始写"交出去，Esc 或"取消"收起。
export default {
  emits: ["start", "cancel"],
  setup(props, { emit }) {
    const idea = ref("");
    const input = ref(null);
    onMounted(() => input.value.focus());
    const go = () => emit("start", idea.value.trim());
    return { idea, input, go };
  },
  template: `
    <form class="idea" @submit.prevent="go" @keydown.esc="$emit('cancel')">
      <input ref="input" v-model="idea" class="field-input idea__input" type="text" maxlength="2000"
             placeholder="本章要求（可不填）：比如“主角在酒馆遇到一个陌生人”" aria-label="本章要求（可不填）">
      <button type="button" class="soft-btn" @click="$emit('cancel')">取消</button>
      <button type="submit" class="soft-btn soft-btn--deep">开始写</button>
    </form>`,
};
