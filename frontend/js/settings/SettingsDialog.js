import { computed, onMounted, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { SETTINGS } from "../labels/settings.js";
import SkillsPane from "../skills/SkillsPane.js";
import { Glyph, Segmented, StateBlock } from "../ui/index.js";
import ProviderList from "./ProviderList.js";
import ProviderPane from "./ProviderPane.js";
import StoragePane from "./StoragePane.js";
import TaskModels from "./TaskModels.js";

// 左边的分类，各有哪几页；第一页是点分类时开的。加一类：这里加一行，下面加它的内容。
const GROUPS = [
  { id: "ai", pages: ["tasks", "providers"] },
  { id: "skills", pages: ["skills"] },
  { id: "storage", pages: ["storage"] },
];

// 设置窗口：左边是分类，右边是内容。哪一页都能开（挂在外壳上）。
// settings 就是 GET /api/settings 的返回，还没到是空，窗口照样先开；这里不发请求，改了什么往外抛，外面存好以后把新的 settings 传回来。
export default {
  components: { Glyph, ProviderList, ProviderPane, Segmented, SkillsPane, StateBlock, StoragePane, TaskModels },
  props: {
    settings: { type: Object, default: null },
    storage: { type: Object, default: null }, // 书籍保存位置；change 是换到哪一步了。都见 app/storage.js
    change: { type: Object, required: true },
    skills: { type: Object, required: true }, // 装着的 Skill 和能对它做的事，见 app/skills.js；那一页自己写在读、没读出来
    skillActions: { type: Object, required: true },
    bookSkills: { type: Object, default: null }, // 开着的这本书在用的，见 app/skills.js；没开着书是空
    failed: { type: String, default: "" }, // 没读出来的原因
    startPage: { type: String, default: "" }, // tasks | providers | skills | storage；空是看连没连过服务商
    startProvider: { type: String, default: "" }, // 直接开哪一家
    busy: { type: Object, default: null }, // { where: "connect" | "model", provider }
    outcome: { type: Object, default: null }, // { where, provider, ok, text }：上一个动作的结果，见 ProviderPane
    refreshing: { type: Array, default: () => [] }, // 正在后台问模型清单的那几家
  },
  emits: ["close", "reload", "connect", "disconnect", "add-model", "remove-model", "favorite", "refresh", "default", "assign", "compact", "open-site", "open-folder", "pick-folder", "give-folder", "move-books", "keep-folder"],
  setup(props, { emit }) {
    const dialog = ref(null);
    const chosen = ref(props.startPage);
    const providerId = ref(props.startProvider);
    // 没选过页：一家都没连时先去连，不然先看模型分配
    const page = computed(() => chosen.value || (props.settings && !props.settings.providers.some((p) => p.connected) ? "providers" : "tasks"));
    const group = computed(() => GROUPS.find((g) => g.pages.includes(page.value)));
    const provider = computed(() => (page.value === "providers" && props.settings?.providers.find((p) => p.id === providerId.value)) || null);
    const ready = computed(() => !!(page.value === "storage" ? props.storage : props.settings));
    function open(next, id = "") {
      chosen.value = next;
      providerId.value = id;
    }
    const tabs = computed(() => group.value.pages.map((value) => ({ value, label: SETTINGS.pages[value] })));
    onMounted(() => dialog.value.showModal());
    const onBackdrop = (e) => e.target === dialog.value && emit("close");
    return { dialog, page, group, provider, ready, open, tabs, onBackdrop, GROUPS, SETTINGS, COMMON };
  },
  template: `
    <dialog ref="dialog" class="ui-root ui-on-paper ui-dialog st-dialog" :aria-label="SETTINGS.title" @cancel.prevent="$emit('close')" @click="onBackdrop">
      <nav class="st-nav" :aria-label="SETTINGS.title"><b>{{ SETTINGS.title }}</b>
        <button v-for="g in GROUPS" :key="g.id" type="button" class="st-nav__item" :class="{ 'st-nav__item--on': g === group }" :aria-current="g === group ? 'page' : null"
                @click="g !== group && open(g.pages[0])">{{ SETTINGS.groups[g.id] }}</button></nav>
      <SkillsPane v-if="page === 'skills'" :shelf="skills" :actions="skillActions" :in-book="bookSkills" @close="$emit('close')" />
      <div v-else class="st-main">
        <div class="st-head">
          <button v-if="provider" type="button" class="st-back" @click="open('providers')">{{ SETTINGS.allProviders }}</button>
          <Segmented v-else-if="tabs.length > 1 && ready" :model-value="page" :options="tabs" :label="SETTINGS.groups[group.id]" @update:model-value="open" />
          <b v-else>{{ SETTINGS.groups[group.id] }}</b><span class="ui-sp"></span>
          <button type="button" class="ui-icon ui-icon--s" :aria-label="COMMON.close" @click="$emit('close')"><Glyph name="close" :size="13" /></button></div>
        <StateBlock v-if="!ready" class="st-wait" :kind="failed ? 'error' : 'loading'" :text="failed" @retry="$emit('reload')" />
        <ProviderPane v-else-if="provider" :key="provider.id" :provider="provider" :default-using="settings.default.using" :busy="busy" :outcome="outcome" :refreshing="refreshing.includes(provider.id)"
                      @connect="$emit('connect', $event)" @disconnect="$emit('disconnect', $event)" @add-model="$emit('add-model', $event)" @remove-model="$emit('remove-model', $event)"
                      @favorite="$emit('favorite', $event)" @refresh="$emit('refresh', $event)" @default="$emit('default', $event)" @open-site="$emit('open-site', $event)" />
        <ProviderList v-else-if="page === 'providers'" :providers="settings.providers" @open="open('providers', $event)" />
        <TaskModels v-else-if="page === 'tasks'" :settings="settings" @default="$emit('default', $event)" @assign="$emit('assign', $event)"
                    @compact="$emit('compact', $event)" @go-providers="open('providers')" />
        <StoragePane v-else :storage="storage" :change="change" @open-folder="$emit('open-folder')" @pick-folder="$emit('pick-folder')"
                     @give-folder="$emit('give-folder', $event)" @move-books="$emit('move-books', $event)" @keep-folder="$emit('keep-folder')" />
      </div>
    </dialog>`,
};
