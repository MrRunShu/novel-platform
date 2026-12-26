import { onMounted, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SETTINGS } from "../labels/settings.js";
import { Glyph, Segmented, StateBlock } from "../ui/index.js";
import ProviderPane from "./ProviderPane.js";
import StoragePane from "./StoragePane.js";
import TaskModels from "./TaskModels.js";

// 设置窗口：居中 860×690，三个标签。哪一页都能开（挂在外壳上）。
// settings 就是 GET /api/settings 的返回，还没到是空，窗口照样先开；这里不发请求，改了什么往外抛，外面存好以后把新的 settings 传回来。
export default {
  components: { Glyph, ProviderPane, Segmented, StateBlock, StoragePane, TaskModels },
  props: {
    settings: { type: Object, default: null },
    storage: { type: Object, default: null }, // 书籍保存位置；change 是换到哪一步了。都见 app/storage.js
    change: { type: Object, required: true },
    failed: { type: String, default: "" }, // 没读出来的原因
    startTab: { type: String, default: "providers" }, // providers | tasks | storage
    busy: { type: Object, default: null }, // { where: "connect" | "model", provider }
    outcome: { type: Object, default: null }, // { where, provider, ok, text }：上一个动作的结果，见 ProviderPane
  },
  emits: ["close", "reload", "connect", "disconnect", "add-model", "remove-model", "favorite", "default", "assign", "compact", "open-site", "open-folder", "pick-folder", "give-folder", "move-books", "keep-folder"],
  setup(props, { emit }) {
    const dialog = ref(null);
    const tab = ref(props.startTab);
    onMounted(() => dialog.value.showModal());
    const onBackdrop = (e) => e.target === dialog.value && emit("close");
    const TABS = Object.entries(SETTINGS.tabs).map(([value, label]) => ({ value, label }));
    return { dialog, tab, onBackdrop, TABS, SETTINGS, COMMON };
  },
  template: `
    <dialog ref="dialog" class="ui-root ui-on-paper ui-dialog st-dialog" :aria-label="SETTINGS.title" @cancel.prevent="$emit('close')" @click="onBackdrop">
      <div class="st-head"><b>{{ SETTINGS.title }}</b><Segmented v-model="tab" :options="TABS" :label="SETTINGS.title" /><span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s" :aria-label="COMMON.close" @click="$emit('close')"><Glyph name="close" :size="13" /></button></div>
      <StateBlock v-if="!(tab === 'storage' ? storage : settings)" class="st-wait" :kind="failed ? 'error' : 'loading'" :text="failed" @retry="$emit('reload')" />
      <ProviderPane v-else-if="tab === 'providers'" :providers="settings.providers" :default-using="settings.default.using" :busy="busy" :outcome="outcome"
                    @connect="$emit('connect', $event)" @disconnect="$emit('disconnect', $event)" @add-model="$emit('add-model', $event)"
                    @remove-model="$emit('remove-model', $event)" @favorite="$emit('favorite', $event)" @default="$emit('default', $event)" @open-site="$emit('open-site', $event)" />
      <TaskModels v-else-if="tab === 'tasks'" :settings="settings" @default="$emit('default', $event)" @assign="$emit('assign', $event)"
                  @compact="$emit('compact', $event)" @go-providers="tab = 'providers'" />
      <StoragePane v-else :storage="storage" :change="change" @open-folder="$emit('open-folder')" @pick-folder="$emit('pick-folder')"
                   @give-folder="$emit('give-folder', $event)" @move-books="$emit('move-books', $event)" @keep-folder="$emit('keep-folder')" />
    </dialog>`,
};
