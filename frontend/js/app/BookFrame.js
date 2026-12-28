import { computed, inject, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api } from "../api.js";
import { openBook } from "../book/book.js";
import { openChat } from "../book/chat.js";
import { resource, use } from "../book/resource.js";
import { cardNodes } from "../book/shapes.js";
import { create, remove, rename } from "../book/story.js";
import { COMMON, CREATE, REMOVE } from "../labels/base.js";
import Sidebar from "../shell/Sidebar.js";
import { CreateForm, FormPopover, StateBlock, TwoPane, dropDrafts, emptyDraft, isDirty, openDraftsOf, reasonOf, refId, refType, useDraft, useTask } from "../ui/index.js";
import { landHere } from "../ui/land.js";
import { useShelf } from "../worldtemplates/useShelf.js";
import { openAnswerBack } from "./answerBack.js";
import { provideBook, useGoTo } from "./bookContext.js";
import ChatSide from "./ChatSide.js";
import { openDesk } from "./desk.js";
import { APP, PLACES, REMOVING } from "./labels.js";
import { ask, say } from "./notice.js";
import { usePref } from "./prefs.js";
import { defaultModel } from "./settings.js";
import { bookRows, books } from "./shelf.js";
import { offerUndo } from "./undo.js";

const FORM_LEFT = { open: 256, folded: 72 }; // 新建框贴着侧栏的右边
const FORM_TOP = 150;
const ARRIVE_MS = 3000; // 走到一页、等它的东西读出来，最多这么久
const LOOK_MS = 60;

// 模板库全软件一份；自己另存过模板以后要重取
const templates = resource(() => api("GET", "/templates"));

// 打开着一本书时的外框：侧栏、右边的聊天栏、新建故事卡和卷的框、断线提示，中间是现在的页。换一本书整个重来（App 里带着 key）。
export default {
  components: { ChatSide, CreateForm, FormPopover, Sidebar, StateBlock, TwoPane },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const id = route.params.book;
    openDraftsOf(id);
    const book = openBook(id, {
      changed: (changeId) => offerUndo(book, changeId, () => chat.reload()), // 对话里那一行也要变成「已撤销」
      moved: () => router.push("/"),
      said(session) {
        book.sessions.load();
        if (session === chat.state.id) chat.reload();
      },
    });
    const chat = openChat(book, { at: () => place.value.scope, kept: usePref(`chat:${id}`, { id: "", aside: "" }) });
    book.readAt = usePref(`read:${id}`, { key: "", no: 0 });
    const tree = use(() => book.tree);
    const inbox = use(() => book.inbox);
    use(() => book.edits); // 没有聊天栏的页也读着：回来时，在别的页改过的不会当成刚改的
    const connect = () => Promise.all([book.connect(), api("POST", `/novels/${id}/opened`)]).catch(() => {}); // 打不开时树也读不到，原因写在那里
    onMounted(connect);
    // 先让这一页出来，聊天的几样随后再读
    const ready = computed(() => !!tree.value.data);
    watch(ready, (now) => now && chat.start().catch(() => {}), { once: true });
    const answerBack = openAnswerBack(book, chat);
    onBeforeUnmount(() => (answerBack.close(), chat.close(), book.close()));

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
    // 故事卡就在聊天栏里填；没有聊天栏的页（总览、正文）和建卷，还用侧栏旁边的框
    async function openForm(kind, { volumeId = null } = {}) {
      if (kind === "card" && route.meta.chat) return desk.newStory({ volumeId, where: volumeId ? `${whereOf(volumeId)}。` : "", called: calledNext(volumeId), names: story.value.map((n) => n.name) });
      form.value = { kind, volumeId };
      await nextTick();
      open();
    }
    const whereOf = (volumeId) => (volumeId ? CREATE.whereVolume(nodes.value.find((n) => n.id === volumeId)?.label || CREATE.volume.title) : CREATE.whereEnd);
    // 建好以后不起名叫什么：排在这一卷、这本书的最后，是全书第几张卡
    function calledNext(volumeId) {
      const upTo = volumeId ? story.value.slice(0, story.value.findIndex((n) => n.id === volumeId) + 1) : story.value;
      return COMMON.nthCard(cardNodes(upTo).length + 1);
    }
    // AI 想一个梗概填进来，再点一次换一个。他自己打了字就不盖
    const idea = reactive({ ...useTask(), given: [] });
    const byHand = computed(() => !!draft.value?.now.premise.trim() && !idea.given.includes(draft.value.now.premise));
    function thinkOf() {
      const it = draft.value;
      return idea.run(async () => {
        const { ideas } = await book.change("POST", "/card-ideas", { volume_id: form.value.volumeId, given: idea.given });
        if (byHand.value) return;
        it.now.premise = ideas[0].text;
        idea.given.push(ideas[0].text);
      });
    }
    const closeForm = () => (drop(), idea.clear(), (form.value = null));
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
      await goTo(`${kind}:${made.id}`);
      if (kind === "card") desk.leadOn(made.id);
    }
    const where = computed(() => whereOf(form.value?.volumeId));

    // ---- 删故事卡、卷：真的删掉，不能撤 ----
    async function removeNode({ ref: target, name }) {
      const node = nodes.value.find((n) => n.id === refId(target));
      const isVolume = refType(target) === "volume";
      const gone = isVolume ? REMOVING.volume(node.children.length, node.chapters) : REMOVING.card(node.planned_chapters);
      const all = [node, ...node.children];
      const leave = () => all.some((n) => n.id === nowId.value) && router.push(`/n/${id}`);
      const work = () => remove(book, target, leave);
      if (!(await ask({ title: REMOVING.title(name), gone, kept: REMOVING.kept, note: REMOVE.final, action: REMOVE.action[node.type], work }))) return;
      for (const n of all) dropDrafts(`${n.type}:${n.id}`);
    }

    // ---- 现在在哪一页，右边的聊天栏 ----
    const nowId = computed(() => route.params.card || route.params.volume || "");
    const nameOf = (nodeId) => nodes.value.find((n) => n.id === nodeId)?.label || COMMON.unnamed;
    const place = computed(() => {
      const { chat: kind } = route.meta;
      if (kind === "card" || kind === "volume") return { kind, id: nowId.value, owner: nowId.value, scope: `${kind}:${nowId.value}`, name: PLACES[kind], label: `${PLACES[kind]} · ${nameOf(nowId.value)}` };
      return { kind: kind || "world", id: "", owner: kind === "lines" ? "" : id, scope: kind || "world", name: PLACES[kind], label: PLACES[kind] };
    });
    const pane = usePref("pane", "both"); // both｜main 聊天收起｜chat 内容收起
    const ways = useGoTo({ router, book, openForm, nowCard: () => route.params.card });
    const goTo = (ref, more) => (pane.value === "chat" && (pane.value = "both"), ways.goTo(ref, more));
    // 聊天里的「查看 ›」：人已经在那一页时，也翻到那一处、亮一下，不能像没点着
    async function show(ref, more = {}) {
      const was = route.fullPath;
      try {
        await goTo(ref === "page:world" ? "kind:" : ref, { fresh: true, ...more });
      } catch (e) {
        return say(reasonOf(e)); // 那样东西已经没了
      }
      if (route.fullPath !== was || more.para != null) return; // 说了是哪一段的，由正文自己翻过去
      await nextTick();
      requestAnimationFrame(() => landHere(document.querySelector(".ui-two__main"), refType(ref)));
    }
    // 清单里的「定位」：在哪一页都走过去，到了闪一下
    async function locate(ref) {
      try {
        await goTo(ref === "page:world" ? "kind:" : ref, { fresh: true });
      } catch (e) {
        return say(reasonOf(e));
      }
      await nextTick();
      const until = Date.now() + ARRIVE_MS;
      const look = () => {
        if (Date.now() > until) return;
        if (wish.value || !landHere(document.querySelector(".ui-two__main"), refType(ref))) setTimeout(look, LOOK_MS);
      };
      setTimeout(look, LOOK_MS);
    }
    const cardIds = () => nodes.value.find((n) => n.id === nowId.value)?.children.map((n) => n.id) || [];
    function leaveChapters(cardId, gone) {
      if (!gone.length) return;
      const view = cardView(cardId);
      if (gone.includes(view.value.chapterId)) view.value = { ...view.value, chapterId: "" };
      for (const id of gone) dropDrafts(`chapter:${id}`);
    }
    const wake = () => pane.value === "main" && (pane.value = "both");
    const { cardView, lineView, wish, seek } = ways;
    const desk = openDesk(book, { chat, place, cardIds, nameOf, goTo, flash, notes: usePref(`notes:${id}`, []), boxAt: usePref(`box:${id}`, ""), wake, leave: leaveChapters, say: (e) => say(reasonOf(e)) });
    use(() => (route.meta.chat === "world" || inbox.value.data?.some((x) => x.type === "template") ? templates : null));
    const shelf = useShelf(() => templates.data || { groups: [], templates: [] });
    shelf.open();

    // 正在新建的故事卡，打到一半的梗概
    const typing = computed(() => desk.typing.value || (form.value && draft.value ? { volumeId: form.value.volumeId, text: draft.value.now.premise } : null));
    provideBook({
      book, chat, desk, place, ready, goTo, show, locate, answerBack, cardView, lineView, wish, seek, title, flash, flashId, shelf, templates, openForm, removeNode, nameOf,
      cards: computed(() => cardNodes(story.value)),
      closable: computed(() => pane.value === "both"),
      closePage: () => (pane.value = "chat"),
      typing: computed(() => (form.value?.kind === "volume" ? null : typing.value)),
    });
    return {
      typing, id, route, router, book, tree, story, books, title, rows: computed(() => bookRows(books.data)), collapsed, form, draft, closeForm, openForm, submit, where, flashId, removeNode, goTo, isDirty, nowId, pane, place,
      idea, byHand, thinkOf, left: computed(() => (collapsed.value ? FORM_LEFT.folded : FORM_LEFT.open)), renameNode: (target, name) => rename(book, target, name),
      night: usePref("read-night", false), connect, defaultModel, newBook: inject("newBook"), openSettings: inject("openSettings"), APP, CREATE, FORM_TOP,
    };
  },
  template: `
    <div class="app ui-root" :class="[route.meta.paper ? 'ui-on-paper' : 'ui-on-card']">
      <div v-if="tree.error && !tree.data" class="app-broken"><StateBlock kind="error" :text="tree.error" @retry="connect(); tree.load()" />
        <button type="button" class="ui-b2" @click="router.push('/')">{{ APP.toShelf }}</button></div>
      <template v-else>
        <Sidebar v-model:collapsed="collapsed" :class="{ 'ui-night': night && route.meta.page === 'read' }" :book="{ id, name: title }" :books="rows" :tree="story" :page="route.meta.page || ''"
                 :current-id="nowId" :default-model="defaultModel()" :draft="typing" :flash-id="flashId" :rename="renameNode"
                 @go="goTo" @shelf="router.push('/')" @remove="removeNode" @add="openForm($event.kind, $event)" @book="router.push('/n/' + $event)" @new-book="newBook" @settings="openSettings" />
        <TwoPane v-if="route.meta.chat" v-model:open="pane" :main-label="place.name">
          <template #main><RouterView /></template><template #chat><ChatSide :closable="pane === 'both'" @close="pane = 'main'" /></template></TwoPane>
        <RouterView v-else />
        <FormPopover v-if="form && draft" :title="CREATE[form.kind].title" :left="left" :top="FORM_TOP" :dirty="isDirty(draft.now)" @close="closeForm">
          <CreateForm v-model="draft.now" :kind="form.kind" :where="where" :names="story.map((n) => n.name)" :busy="draft.busy" :error="draft.error || idea.error || ''"
                      :can-ai="form.kind === 'card' && !byHand" :thinking="!!idea.busy" @ai="thinkOf" @submit="submit" @cancel="closeForm" /></FormPopover>
        <div v-if="book.link.lost" class="app-lost" role="status">{{ APP.lost }}</div>
      </template>
    </div>`,
};
