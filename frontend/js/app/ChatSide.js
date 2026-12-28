import { computed, inject, ref, watch } from "vue";
import { toRun } from "../book/cardShapes.js";
import { countInbox, oneByOne } from "../book/inbox.js";
import { queueCards } from "../chatpanel/cardQueue.js";
import { refGroups } from "../book/refGroups.js";
import { use } from "../book/resource.js";
import { useEdits } from "../book/useEdits.js";
import ChatPanel from "../chatpanel/ChatPanel.js";
import { reasonOf, refId, refType } from "../ui/index.js";
import { useBook } from "./bookContext.js";
import { DESK } from "./labels.js";
import { nextBox } from "./nextBox.js";
import { say } from "./notice.js";
import { usePref } from "./prefs.js";
import { REVIEW } from "../review/labels.js";
import { reviewOwner, roundOf } from "../review/model.js";
import { ownModel } from "../settings/modelOptions.js";
import { settings, settingsEvents } from "./settings.js";
import { skills } from "./skills.js";
import { undoChange, undoEdit } from "./undo.js";

const BUSY = 409;
const KEPT = 20; // 记住最近几次审核他说过什么

// 右边的聊天栏，各页共用一个：换页时它不重开，回到一半的话、打到一半的字都在。
export default {
  components: { ChatPanel },
  props: { closable: Boolean },
  emits: ["close"],
  setup() {
    const { book, chat, desk, place, ready, goTo, show, locate, wish, shelf, nameOf } = useBook();
    const openSettings = inject("openSettings");
    use(() => skills);
    const next = use(() => (ready.value ? book.next(place.value.kind === "card" ? place.value.id : "") : null));

    const conversation = computed(() => ({ id: chat.state.id, state: chat.state.state, error: chat.state.error, rows: chat.rows.filter((r) => r.kind !== "card") }));
    const status = computed(() => settings.data && { settings: settings.data, usedTokens: chat.state.usedTokens, compacting: chat.state.compacting });

    const editsRead = use(() => book.edits);
    const edits = useEdits(() => editsRead.value, () => !!chat.state.reply);

    // ---- 正在干的活 ----
    const job = computed(() => book.jobOf(place.value.owner));
    const stoppingId = ref("");
    // 开书问着他的时候就不是在干活：那件活收尾的消息晚到一步，「正在……」不能还亮着
    const asking = computed(() => desk.cards.value.some((c) => c.id.startsWith("open:")));
    const running = computed(() => (job.value?.state === "running" && !(job.value.kind === "opening" && asking.value) ? { ...toRun(job.value), stopping: job.value.id === stoppingId.value } : null));
    const soft = (work) => Promise.resolve(work).catch((e) => say(reasonOf(e))); // 按钮旁边没有写原因的地方，底下说一句
    function stopJob() {
      stoppingId.value = job.value.id;
      soft(book.change("POST", `/jobs/${job.value.id}/stop`)).finally(() => (stoppingId.value = ""));
    }

    const composer = computed(() => {
      const notes = desk.notes.value;
      return { place: place.value.label, quotes: desk.quotes.value, notes, handoff: notes.length ? DESK.byNotes(notes.length) : "" };
    });

    // ---- 审核：正在审的那一行、审完的结果卡 ----
    // chosen 是他对哪一次说过现在看、先放着，记在浏览器里；left 还等他定几件，待处理没读出来是 null；crowded 是下面有别的卡等着他
    const chosen = usePref(`reviews:${book.id}`, {});
    const choose = (id, how) => (chosen.value = Object.fromEntries([...Object.entries(chosen.value).filter(([key]) => key !== id), [id, how]].slice(-KEPT)));
    const isHere = (row) => place.value.kind === "card" && refId(row.link) === place.value.id;
    const see = (row) => goTo(row.link, { review: row.review.id });
    const auditing = computed(() => {
      const now = place.value.kind === "card" && book.jobOf(reviewOwner(place.value.id));
      return now && now.kind === "review" && now.state === "running" ? now : null;
    });
    const review = computed(() => ({
      line: auditing.value && REVIEW.nowIn(DESK.nowDoing(auditing.value.label), roundOf(auditing.value.detail.review_id, { step: auditing.value.step, round: auditing.value.detail.round })),
      toRunning: () => soft(goTo(`inbox:${place.value.id}`, { review: auditing.value.detail.review_id })),
      latest: chat.rows.findLast((r) => r.kind === "review" && isHere(r))?.review.id,
      about: (row) => (isHere(row) ? "" : DESK.otherCard(nameOf(refId(row.link)))),
      crowded: desk.cards.value.some((c) => !c.canWait),
      chosen: (id) => chosen.value[id] || "",
      left(id) {
        if (!book.inbox.data) return null;
        const own = desk.inbox.value.filter((x) => x.review === id);
        const todo = countInbox(own);
        return { todo, tips: own.length - todo };
      },
      later: (id) => choose(id, "later"),
      see,
      look(row) {
        choose(row.review.id, "now");
        return desk.lookAt(refId(row.link), row.review.id);
      },
    }));

    // ---- 最上面那个框：下一步只在那里 ----
    const openCard = computed(() => (place.value.kind === "card" ? book.card(place.value.id).data : null));
    const front = computed(() => queueCards(desk.cards.value, desk.request.value?.card)[0]); // 右边摆在最前的那张，和 ChatDock 同一种排法
    const step = computed(() => nextBox({ run: running.value, card: front.value, next: next.value?.data, error: next.value?.error, route: openCard.value?.route }));
    const unsure = computed(() => oneByOne(desk.inbox.value)); // 他要逐条确认的，不挡着下一步，只说还有几样
    const going = ref(false);
    async function goNext() {
      if (step.value.state === "here") return desk.pin(front.value.id); // 他收起来的也展开
      if (step.value.state === "see") return soft(goTo(workingOn(next.value.data.target)));
      going.value = true;
      await soft(desk.proceed(place.value.kind === "card" ? place.value.id : ""));
      going.value = false;
    }

    // 正在写的是哪一章就到那一章
    function workingOn(target) {
      const doing = book.jobOf(refId(target))?.detail?.chapter_id;
      return doing ? `chapter:${doing}` : target;
    }

    // ---- 阶段卡上能引用的：点了「添加」才去读，这几份不小 ----
    const picking = ref(false);
    const wanted = (of) => use(() => (picking.value ? of() : null));
    const [lines, world, toc] = [() => book.lines, () => book.world, () => book.toc].map(wanted);
    const groups = computed(() => refGroups({ lines: lines.value?.data, world: world.value?.data, toc: toc.value?.data, route: place.value.kind === "card" ? book.card(place.value.id).data?.route : null }));

    // ---- 记录里一行上的事 ----
    // 刚建好的卡接着在起草，占着它撤不了：停下起草再撤
    const takeBack = (undo) => undo().catch(async (e) => {
      if (e.status !== BUSY || !(await desk.stopDrafting())) throw e;
      return undo();
    });
    const rowActions = {
      undo: async (row) => (await takeBack(() => undoChange(book, row.change_id))) && chat.reload(),
      retry: () => chat.retry(),
      next: (row) => desk.proceed(row.step.target.split(":")[1] || ""),
      async rewind(row) {
        const left = await chat.rewind(row);
        if (left.length) say(DESK.left(left.length));
      },
      fork: (row) => chat.fork(row),
      reask: (row) => book.change("POST", "/opening/reask", { slot: row.reask }),
    };
    // 在「写好了」的卡上对整章说的一句：左边翻到那一章，看着它改
    async function opinion(chapterId, text) {
      const { card_id: cardId } = await book.get(`/chapters/${chapterId}`);
      await book.change("POST", `/cards/${cardId}/rework`, { notes: [{ chapter_id: chapterId, text }] });
      if (place.value.kind === "card" && place.value.id === cardId) await goTo(`chapter:${chapterId}`);
    }
    const actions = {
      opinion,
      send: desk.say,
      row: (row, name) => rowActions[name](row),
      card: desk.act,
      undoEdit: (id) => takeBack(() => undoEdit(book, id)),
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
    // 问「主角这样写，可以吗」、「第 3 步有个问题」：左边自己翻到要他看的那一处，一件只翻一次
    const flipped = new Set();
    const aboutHere = { world: (c) => c.id.startsWith("open:") && c.details && refType(c.link) !== "template", card: (c) => refType(c.link || "") === "step" };
    const toShow = computed(() => desk.cards.value.find((c) => aboutHere[place.value.kind]?.(c)));
    watch(toShow, (card) => {
      if (!card || flipped.has(card.id) || wish.value) return;
      flipped.add(card.id);
      show(card.link);
    }, { immediate: true });
    const onChat = (choice) => settingsEvents.assign({ task: "chat", ...choice });
    return {
      groups, picking, skills, book, chat, desk, shelf, show, locate, edits, next, conversation, status, running, step, going, goNext, unsure, composer, review, actions, request, openSession, stopJob, soft, openSettings,
      setModel: (picked) => onChat({ ...picked, effort: "" }),
      setEffort: (effort) => onChat({ ...ownModel(settings.data, "chat"), effort }), // 没单独选模型的，不能因此写死成现在这个
      toInbox: () => goTo(place.value.kind === "card" ? "inbox:" : place.value.kind === "volume" ? `volume:${place.value.id}` : "page:world"),
    };
  },
  template: `
    <ChatPanel :sessions="book.sessions.data" :conversation="conversation" :reply="chat.state.reply" :job="running" :cards="desk.cards.value" :composer="composer" :step="step" :unsure="unsure" :edits="edits" :next="next?.data" :step-busy="going || !!running?.stopping" :status="status" :request="request"
               :shelf="shelf" :skills="skills" :review="review" :ref-groups="groups" :closable="closable" :actions="actions" @close="$emit('close')" @need-refs="picking = true" @go="show" @look="locate" @inbox="toInbox" @reload="chat.reload()" @open-session="openSession" @new-session="chat.show('')"
               @next="goNext" @stop-reply="soft(chat.stop())" @stop-job="stopJob" @handoff="soft(desk.handOver())" @only-notes="soft(desk.submitNotes())" @drop-note="desk.dropNote" @drop-quote="desk.dropQuote"
               @model="setModel" @effort="setEffort" @more="openSettings('providers')" @fill-context="openSettings('providers', status.settings.tasks.chat.using.provider)" @compact="soft(chat.compact())" />`,
};
