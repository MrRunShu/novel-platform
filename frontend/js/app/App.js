import { computed, provide, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { use } from "../book/resource.js";
import { COMMON, CREATE } from "../labels/base.js";
import { STORAGE } from "../labels/settings.js";
import SettingsDialog from "../settings/SettingsDialog.js";
import { ConfirmDialog, CreateForm, Dialog, Glyph, emptyDraft, isDirty, useTask } from "../ui/index.js";
import { hush, notice, say } from "./notice.js";
import { books, createBook } from "./shelf.js";
import { doing, settings, settingsEvents } from "./settings.js";
import { bookSkills, skillActions, skills } from "./skills.js";
import { change, storage, storageEvents } from "./storage.js";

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
    use(() => (open.value === "settings" ? storage : null));
    use(() => (open.value === "settings" ? skills : null));
    const inBook = computed(() => (open.value === "settings" && route.params.book ? bookSkills(route.params.book) : null));
    use(() => inBook.value);
    watch(() => change.done, (done) => done && router.push("/")); // 书换了地方，开着的那本先收起来
    watch(() => change.busy, (busy) => {
      if (!busy && open.value !== "settings" && (change.error || change.done)) say(change.error || STORAGE.done(change.done));
    });
    // 换到一半可以关掉窗口；没在换的话，上一次的结果和问到一半的不留到下次打开
    const closeSettings = () => ((open.value = ""), change.busy || storageEvents["keep-folder"]());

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
    // 直接开哪一页、哪一家；都不给就由设置窗口定
    const startAt = ref({});
    provide("openSettings", (page = "", provider = "") => {
      startAt.value = { page, provider };
      open.value = "settings";
    });
    provide("newBook", () => (open.value = "new-book"));
    const names = computed(() => (books.data || []).map((b) => b.name).filter(Boolean));
    return { route, notice, open, startAt, draft, busy, error, names, create, closeNew, isDirty, settings, doing, settingsEvents, skills, skillActions, inBook, storage, change, storageEvents, closeSettings, CREATE };
  },
  template: `
    <RouterView v-slot="{ Component }"><component :is="Component" :key="route.params.book || ''" /></RouterView>
    <SettingsDialog v-if="open === 'settings'" :settings="settings.data" :storage="storage.data" :change="change" :skills="skills" :skill-actions="skillActions" :book-skills="inBook" :failed="settings.error || storage.error" :busy="doing.busy" :outcome="doing.outcome" :refreshing="doing.refreshing"
                    :start-page="startAt.page" :start-provider="startAt.provider"
                    v-on="{ ...settingsEvents, ...storageEvents }" @close="closeSettings" @reload="settings.load(), storage.load()" />
    <Dialog v-if="open === 'new-book'" :title="CREATE.book.title" :dirty="isDirty(draft)" @close="closeNew">
      <CreateForm v-model="draft" kind="book" :names="names" :busy="!!busy" :error="error" @submit="create" @cancel="closeNew" /></Dialog>
    <ConfirmDialog v-if="notice.asking" v-bind="notice.asking.words" @done="notice.asking.answer(true)" @cancel="notice.asking.answer(false)" />
    <Teleport to="body"><Said v-if="notice.said" :key="notice.said.text" :said="notice.said" class="ui-root" /></Teleport>`,
};
