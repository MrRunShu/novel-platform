import { onMounted, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SETTINGS, STORAGE } from "../labels/settings.js";
import { Glyph, Segmented } from "../ui/index.js";
import ProviderPane from "./ProviderPane.js";
import TaskModels from "./TaskModels.js";

// 设置窗口：居中 860×664，三个标签。哪一页都能开（挂在外壳上）。
// settings 就是 GET /api/settings 的返回；这里不发请求，改了什么往外抛，外面存好以后把新的 settings 传回来。
export default {
  components: { Glyph, ProviderPane, Segmented, TaskModels },
  props: {
    settings: { type: Object, required: true },
    dataDir: { type: String, default: "" }, // 书籍保存位置：这一版只显示，不能改
    startTab: { type: String, default: "providers" }, // providers | tasks | storage
    busy: { type: Object, default: null }, // { where: "connect" | "model", provider }
    outcome: { type: Object, default: null }, // { where, provider, ok, text }：上一个动作的结果，见 ProviderPane
  },
  emits: ["close", "connect", "disconnect", "add-model", "remove-model", "favorite", "default", "assign", "compact", "open-site", "open-folder"],
  setup(props, { emit }) {
    const dialog = ref(null);
    const tab = ref(props.startTab);
    onMounted(() => dialog.value.showModal());
    const onBackdrop = (e) => e.target === dialog.value && emit("close");
    const TABS = Object.entries(SETTINGS.tabs).map(([value, label]) => ({ value, label }));
    return { dialog, tab, onBackdrop, TABS, SETTINGS, STORAGE, COMMON };
  },
  template: `
    <dialog ref="dialog" class="ui-root ui-on-paper ui-dialog st-dialog" :aria-label="SETTINGS.title" @cancel.prevent="$emit('close')" @click="onBackdrop">
      <div class="st-head"><b>{{ SETTINGS.title }}</b><Segmented v-model="tab" :options="TABS" :label="SETTINGS.title" /><span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s" :aria-label="COMMON.close" @click="$emit('close')"><Glyph name="close" :size="13" /></button></div>
      <ProviderPane v-if="tab === 'providers'" :providers="settings.providers" :default-using="settings.default.using" :busy="busy" :outcome="outcome"
                    @connect="$emit('connect', $event)" @disconnect="$emit('disconnect', $event)" @add-model="$emit('add-model', $event)"
                    @remove-model="$emit('remove-model', $event)" @favorite="$emit('favorite', $event)" @default="$emit('default', $event)" @open-site="$emit('open-site', $event)" />
      <TaskModels v-else-if="tab === 'tasks'" :settings="settings" @default="$emit('default', $event)" @assign="$emit('assign', $event)"
                  @compact="$emit('compact', $event)" @go-providers="tab = 'providers'" />
      <div v-else class="st-body st-body--one">
        <div class="st-f"><span class="st-f__label">{{ STORAGE.dir }}</span>
          <div class="st-key st-key--saved"><code class="st-key__path" :title="dataDir">{{ dataDir }}</code><span class="ui-sp"></span>
            <button type="button" class="ui-lk" @click="$emit('open-folder')">{{ COMMON.openFolder }}</button></div></div>
        <div class="st-note">{{ STORAGE.note }}</div>
      </div>
    </dialog>`,
};
