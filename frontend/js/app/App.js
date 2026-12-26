import { computed, onMounted, provide, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api } from "../api.js";
import { use } from "../book/resource.js";
import { COMMON, CREATE } from "../labels/base.js";
import SettingsDialog from "../settings/SettingsDialog.js";
import { ConfirmDialog, CreateForm, Dialog, Glyph, emptyDraft, isDirty, useTask } from "../ui/index.js";
import { hush, notice } from "./notice.js";
import { books, createBook, openFolder } from "./shelf.js";
import { doing, settings, settingsEvents } from "./settings.js";

// 底下说的一句，能带一个「撤销」。
const Said = {
  components: { Glyph },
  props: { said: { type: Object, required: true } },
  setup(props) {
    const { busy, error, run } = useTask();
    return { busy, error, hush, undo: () => run(props.said.undo), COMMON };
  },
  template: `
    <div class="app-said" role="status"><span>{{ error || said.text }}</span>
      <button v-if="said.undo" type="button" :disabled="busy" @click="undo">{{ COMMON.undo }}</button>
      <button type="button" :aria-label="COMMON.close" :title="COMMON.close" @click="hush"><Glyph name="close" :size="12" /></button></div>`,
};

// 最外面一层：现在的页面，和哪一页都能弹出来的几样：设置、新建小说、确认框、底下说的一句。
export default {
  components: { ConfirmDialog, CreateForm, Dialog, Said, SettingsDialog },
  setup() {
    const route = useRoute();
    const router = useRouter();
    use(() => books);
    use(() => settings);
    const open = ref(""); // settings｜new-book
    const place = ref("");
    onMounted(async () => (place.value = (await api("GET", "/storage")).dir));

    const draft = ref(emptyDraft());
    const { busy, error, run, clear } = useTask();
    const closeNew = () => ((open.value = ""), (draft.value = emptyDraft()), clear());
    // 建好先去定世界
    const create = ({ name }) =>
      run(async () => {
        const id = await createBook(name);
        closeNew();
        router.push(`/n/${id}/world`);
      });
    provide("openSettings", () => (open.value = "settings"));
    provide("newBook", () => (open.value = "new-book"));
    const names = computed(() => (books.data || []).map((b) => b.name).filter(Boolean));
    return { route, notice, open, place, draft, busy, error, names, create, closeNew, isDirty, settings, doing, settingsEvents, openFolder, CREATE };
  },
  template: `
    <RouterView v-slot="{ Component }"><component :is="Component" :key="route.params.book || ''" /></RouterView>
    <SettingsDialog v-if="open === 'settings' && settings.data" :settings="settings.data" :data-dir="place" :busy="doing.busy" :outcome="doing.outcome"
                    v-on="settingsEvents" @open-folder="openFolder()" @close="open = ''" />
    <Dialog v-if="open === 'new-book'" :title="CREATE.book.title" :dirty="isDirty(draft)" @close="closeNew">
      <CreateForm v-model="draft" kind="book" :names="names" :busy="!!busy" :error="error" @submit="create" @cancel="closeNew" /></Dialog>
    <ConfirmDialog v-if="notice.asking" v-bind="notice.asking.words" @done="notice.asking.answer(true)" @cancel="notice.asking.answer(false)" />
    <Teleport to="body"><Said v-if="notice.said" :key="notice.said.text" :said="notice.said" class="ui-root" /></Teleport>`,
};
