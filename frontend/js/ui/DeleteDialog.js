import { COMMON, REMOVE } from "../labels/base.js";
import Dialog from "./Dialog.js";

// 删除确认：删哪个、什么跟着没、什么不动。跟着没的数量由后端给，这里只显示。
export default {
  components: { Dialog },
  props: {
    title: { type: String, required: true }, // 例：删除「欠债三亿的冒险者」？
    gone: { type: String, required: true },
    kept: { type: String, default: "" },
    action: { type: String, required: true }, // 按钮上的字，REMOVE.action 里取
    busy: Boolean,
    error: { type: String, default: "" },
  },
  emits: ["confirm", "cancel"],
  setup: () => ({ COMMON, REMOVE }),
  template: `
    <Dialog :title="title" :width="440" work alert @close="!busy && $emit('cancel')">
      <div class="fm-kv"><span class="fm-kv__k fm-kv__k--gone">{{ REMOVE.gone }}</span><span class="fm-kv__v">{{ gone }}</span></div>
      <div v-if="kept" class="fm-kv"><span class="fm-kv__k fm-kv__k--kept">{{ REMOVE.kept }}</span><span class="fm-kv__v">{{ kept }}</span></div>
      <div class="fm-hint">{{ REMOVE.final }}</div>
      <span v-if="error" class="fm-warn" role="alert">{{ error }}</span>
      <div class="fm-acts"><span class="ui-sp"></span>
        <button type="button" class="ui-b2" :disabled="busy" @click="$emit('cancel')">{{ COMMON.cancel }}</button>
        <button type="button" class="ui-del" :disabled="busy" @click="$emit('confirm')">{{ busy ? REMOVE.busy : action }}</button>
      </div>
    </Dialog>`,
};
