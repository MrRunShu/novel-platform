import { computed, inject, ref, watch } from "vue";
import { toRun } from "../book/cardShapes.js";
import { use } from "../book/resource.js";
import ChatPanel from "../chatpanel/ChatPanel.js";
import { reasonOf } from "../ui/index.js";
import { useBook } from "./bookContext.js";
import { DESK } from "./labels.js";
import { say } from "./notice.js";
import { settings, settingsEvents } from "./settings.js";
import { undoChange } from "./undo.js";

// 右边的聊天栏，各页共用一个：换页时它不重开，回到一半的话、打到一半的字都在。
export default {
  components: { ChatPanel },
  props: { closable: Boolean },
  emits: ["close"],
  setup() {
    const { book, chat, desk, place, ready, goTo, shelf } = useBook();
    const openSettings = inject("openSettings");
    const next = use(() => (ready.value ? book.next(place.value.kind === "card" ? place.value.id : "") : null));

    const conversation = computed(() => ({ id: chat.state.id, state: chat.state.state, error: chat.state.error, rows: chat.rows.filter((r) => r.kind !== "card") }));
    const status = computed(() => settings.data && { settings: settings.data, usedTokens: chat.state.usedTokens, compacting: chat.state.compacting });

    // ---- 正在干的活 ----
    const job = computed(() => book.jobOf(place.value.owner));
    const stoppingId = ref("");
    const running = computed(() => (job.value?.state === "running" ? { ...toRun(job.value), stopping: job.value.id === stoppingId.value } : null));
    const soft = (work) => Promise.resolve(work).catch((e) => say(reasonOf(e))); // 按钮旁边没有写原因的地方，底下说一句
    function stopJob() {
      stoppingId.value = job.value.id;
      soft(book.change("POST", `/jobs/${job.value.id}/stop`)).finally(() => (stoppingId.value = ""));
    }

    const composer = computed(() => {
      const notes = desk.notes.value;
      const step = next.value?.data;
      const hint = notes.length ? DESK.byNotes(notes.length) : step?.text || "";
      return { place: place.value.label, quotes: desk.quotes.value, notes, handoff: { hint, disabled: !notes.length && (!step || step.kind === "busy") } };
    });

    // ---- 记录里一行上的事 ----
    const rowActions = {
      undo: async (row) => (await undoChange(book, row.change_id)) && chat.reload(),
      retry: () => chat.retry(),
      next: (row) => desk.proceed(false, row.step.target.split(":")[1] || ""),
      async rewind(row) {
        const left = await chat.rewind(row);
        if (left.length) say(DESK.left(left.length));
      },
      fork: (row) => chat.fork(row),
    };
    const actions = {
      send: desk.say,
      row: (row, name) => rowActions[name](row),
      card: desk.act,
      searchSessions: chat.search,
      renameSession: chat.rename,
      removeSession: chat.remove,
    };
    // 搜到的那句话：记录读出来以后按它找到那一行
    const request = ref(null);
    watch(desk.request, (now) => (request.value = now));
    async function openSession({ id, row }) {
      if (id !== chat.state.id) await chat.show(id);
      const hit = row && chat.rows.find((r) => r.uuid === row);
      if (hit) request.value = { row: hit.id };
    }
    const onChat = (choice) => settingsEvents.assign({ task: "chat", ...choice });
    const using = () => settings.data.tasks.chat.using;
    return {
      book, chat, desk, shelf, goTo, conversation, status, running, composer, actions, request, openSession, stopJob, soft, openSettings,
      setModel: (picked) => onChat({ ...picked, effort: "" }),
      setEffort: (effort) => onChat({ provider: using().provider, model: using().model, effort }),
      toInbox: () => goTo(place.value.kind === "card" ? "inbox:" : place.value.kind === "volume" ? `volume:${place.value.id}` : "page:world"),
    };
  },
  template: `
    <ChatPanel :sessions="book.sessions.data" :conversation="conversation" :reply="chat.state.reply" :job="running" :cards="desk.cards.value" :composer="composer" :status="status" :request="request"
               :shelf="shelf" :closable="closable" :actions="actions" @close="$emit('close')" @go="goTo" @inbox="toInbox" @reload="chat.reload()" @open-session="openSession" @new-session="chat.show('')"
               @stop-reply="soft(chat.stop())" @stop-job="stopJob" @handoff="soft(desk.handOver())" @only-notes="soft(desk.submitNotes())" @drop-note="desk.dropNote" @drop-quote="desk.dropQuote"
               @model="setModel" @effort="setEffort" @more="openSettings" @fill-context="openSettings" @compact="soft(chat.compact())" />`,
};
