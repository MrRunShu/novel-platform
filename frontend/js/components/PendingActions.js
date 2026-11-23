import { ref } from "vue";
import { api, errorText } from "../api.js";
import { LINES } from "../labels.js";
import { refreshSuggestions } from "../stores/chat.js";

// 待确认的东西（线、线上的记录、资源）后面的"采纳 / 拒绝"：id 全书唯一，四种待确认共用一对接口，所以这里只认 id。
// base 给了就用它代替"待确认对象"的接口：路径接在 /novels/<书> 后面，下面是 accept / reject（能力与规则的待确认修改只有一份，没有 id）。
// done 带上 {verb, result}（接口的返回）。
// 采纳时可以带 {kind, line}（只对线上的记录：改种类、移到别的线）。
export default {
  props: {
    novelId: { type: String, required: true },
    objId: { type: String, default: "" },
    base: { type: String, default: "" },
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
        const target = props.base || `/pending/${encodeURIComponent(props.objId)}`;
        const path = `/novels/${encodeURIComponent(props.novelId)}${target}/${verb}`;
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
