import { ref } from "vue";
import { api, errorText } from "../api.js";
import { LINES } from "../labels.js";
import { refreshSuggestions } from "../stores/chat.js";

// 待确认的东西（线、线上的记录、设定的变化）后面的"采纳 / 拒绝"：id 全书唯一，共用一对接口，所以这里只认 id。
// done 带上 {verb, result}（接口的返回）。
// 采纳时可以带 {kind, line}（只对线上的记录：改种类、移到别的线）。
export default {
  props: {
    novelId: { type: String, required: true },
    objId: { type: String, required: true },
    payload: { type: Object, default: null },
  },
  emits: ["done"],
  setup(props, { emit }) {
    const busy = ref(false);
    const error = ref("");
    async function act(verb) {
      busy.value = true;
      error.value = "";
      try {
        const path = `/novels/${encodeURIComponent(props.novelId)}/pending/${encodeURIComponent(props.objId)}/${verb}`;
        const result = await api("POST", path, verb === "accept" && props.payload ? props.payload : undefined);
        emit("done", { verb, result });
        refreshSuggestions(); // 卡页聊天里"等你确认"那一句的条数跟着变
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    return { busy, error, act, LINES };
  },
  template: `
    <span class="pending-act">
      <span v-if="error" class="form-error" role="alert">{{ error }}</span>
      <button type="button" class="soft-btn soft-btn--deep" :disabled="busy" @click.stop="act('accept')">{{ LINES.adopt }}</button>
      <button type="button" class="soft-btn" :disabled="busy" @click.stop="act('reject')">{{ LINES.reject }}</button>
    </span>`,
};
