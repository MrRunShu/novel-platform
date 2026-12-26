import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api } from "../api.js";
import { openBook } from "../book/book.js";
import { use } from "../book/resource.js";
import { cardNodes } from "../book/shapes.js";
import { create, remove, rename } from "../book/story.js";
import { CREATE, REMOVE } from "../labels/base.js";
import Sidebar from "../shell/Sidebar.js";
import { CreateForm, FormPopover, StateBlock, dropDrafts, emptyDraft, isDirty, openDraftsOf, refId, refType, useDraft } from "../ui/index.js";
import { provideBook, useGoTo } from "./bookContext.js";
import { APP, REMOVING } from "./labels.js";
import { ask } from "./notice.js";
import { usePref } from "./prefs.js";
import { defaultModel } from "./settings.js";
import { bookRows, books } from "./shelf.js";
import { offerUndo } from "./undo.js";

const FORM_LEFT = { open: 256, folded: 72 }; // 新建框贴着侧栏的右边
const FORM_TOP = 150;

// 打开着一本书时的外框：侧栏、新建故事卡和卷的框、断线提示，右边是现在的页。换一本书整个重来（App 里带着 key）。
export default {
  components: { CreateForm, FormPopover, Sidebar, StateBlock },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const id = route.params.book;
    openDraftsOf(id);
    const book = openBook(id, { changed: (changeId) => offerUndo(book, changeId) });
    book.readAt = usePref(`read:${id}`, { key: "", no: 0 });
    const tree = use(() => book.tree);
    const connect = () => Promise.all([book.connect(), api("POST", `/novels/${id}/opened`)]).catch(() => {}); // 打不开时树也读不到，原因写在那里
    onMounted(connect);
    onBeforeUnmount(() => book.close());

    const story = computed(() => book.story.value || []);
    const nodes = computed(() => story.value.flatMap((n) => [n, ...n.children]));
    const meta = use(() => book.meta);
    const title = computed(() => meta.value.data?.title || "");
    watch(title, (now) => (document.title = now || APP.title), { immediate: true });
    onBeforeUnmount(() => (document.title = APP.title));

    // ---- 新建故事卡、卷 ----
    const collapsed = usePref("side-collapsed", false);
    const form = ref(null); // { kind, volumeId }
    const flashId = ref("");
    const { draft, open, save, drop } = useDraft(() => (form.value ? `new:${form.value.kind}/form` : "new:/form"), emptyDraft);
    async function openForm(kind, volumeId = null) {
      form.value = { kind, volumeId };
      await nextTick();
      open();
    }
    const closeForm = () => (drop(), (form.value = null));
    const flash = (madeId) => {
      flashId.value = madeId;
      setTimeout(() => flashId.value === madeId && (flashId.value = ""), 2500);
    };
    async function submit(filled) {
      const { kind, volumeId } = form.value;
      const made = await save(() => create(book, { kind, volumeId, ...filled }));
      if (!made) return;
      form.value = null;
      flash(made.id);
      if (kind === "card") goTo("card:" + made.id);
    }
    const where = computed(() => (form.value?.volumeId ? CREATE.whereVolume(nodes.value.find((n) => n.id === form.value.volumeId)?.name || CREATE.volume.title) : CREATE.whereEnd));

    // ---- 删故事卡、卷：真的删掉，不能撤 ----
    async function removeNode({ ref: target, name }) {
      const node = nodes.value.find((n) => n.id === refId(target));
      const isVolume = refType(target) === "volume";
      const gone = isVolume ? REMOVING.volume(node.children.length, node.chapters) : REMOVING.card(node.planned_chapters);
      const all = [node, ...node.children];
      const leave = () => all.some((n) => n.id === route.params.card) && router.push(`/n/${id}`);
      const work = () => remove(book, target, leave);
      if (!(await ask({ title: REMOVING.title(name), gone, kept: REMOVING.kept, note: REMOVE.final, action: REMOVE.action[node.type], work }))) return;
      for (const n of all) dropDrafts(`${n.type}:${n.id}`);
    }

    const { goTo, cardView, wish } = useGoTo({ router, book, openForm, nowCard: () => route.params.card });
    provideBook({ book, goTo, cardView, wish, title, flash, flashId, cards: computed(() => cardNodes(story.value)) });
    return {
      id, route, router, book, tree, story, books, title, rows: computed(() => bookRows(books.data)), collapsed, form, draft, closeForm, openForm, submit, where, flashId, removeNode, goTo, isDirty,
      left: computed(() => (collapsed.value ? FORM_LEFT.folded : FORM_LEFT.open)), renameNode: (target, name) => rename(book, target, name),
      night: usePref("read-night", false), connect, defaultModel, newBook: inject("newBook"), openSettings: inject("openSettings"), APP, CREATE, FORM_TOP,
    };
  },
  template: `
    <div class="app ui-root" :class="[route.meta.paper ? 'ui-on-paper' : 'ui-on-card']">
      <div v-if="tree.error && !tree.data" class="app-broken"><StateBlock kind="error" :text="tree.error" @retry="connect(); tree.load()" />
        <button type="button" class="ui-b2" @click="router.push('/')">{{ APP.toShelf }}</button></div>
      <template v-else>
        <Sidebar v-model:collapsed="collapsed" :class="{ 'ui-night': night && route.meta.page === 'read' }" :book="{ id, name: title }" :books="rows" :tree="story" :page="route.meta.page || ''"
                 :current-id="route.params.card || ''" :default-model="defaultModel()" :draft="form && draft ? { volumeId: form.volumeId, text: draft.now.premise } : null" :flash-id="flashId" :rename="renameNode"
                 @go="goTo" @shelf="router.push('/')" @remove="removeNode" @add="openForm($event.kind, $event.volumeId)" @book="router.push('/n/' + $event)" @new-book="newBook" @settings="openSettings" />
        <RouterView />
        <FormPopover v-if="form && draft" :title="CREATE[form.kind].title" :left="left" :top="FORM_TOP" :dirty="isDirty(draft.now)" @close="closeForm">
          <CreateForm v-model="draft.now" :kind="form.kind" :where="where" :names="story.map((n) => n.name)" :busy="draft.busy" :error="draft.error" @submit="submit" @cancel="closeForm" /></FormPopover>
        <div v-if="book.link.lost" class="app-lost" role="status">{{ APP.lost }}</div>
      </template>
    </div>`,
};
