import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { api, errorText } from "../api.js";
import { CHAT_SESSIONS } from "../labels.js";
import { renderMarkdown } from "../markdown.js";
import { hideRefs } from "../nodes.js";
import { chat, redrawPage, refillComposer, refreshSuggestions } from "../stores/chat.js";
import { chatSessions, createSession, loadSessions, markUsed } from "../stores/chatSessions.js";
import { loadNovels } from "../stores/novel.js";
import { streamPost } from "../stream.js";
import ChatSessions from "./ChatSessions.js";
import Composer from "./Composer.js";
import ErrorNotice from "./ErrorNotice.js";

const POLL_MS = 1500;
const AiText = {
  props: { text: { type: String, required: true } },
  setup(props) {
    const html = ref("");
    watch(() => props.text, async (text) => { html.value = await renderMarkdown(text); }, { immediate: true });
    return { html };
  },
  template: `<div class="ai-md md" v-html="html"></div>`,
};

// 程序放进对话里的行（event -> 一句话）；没列的不显示
const SAID = {
  changed: (d) => `已改：${hideRefs(d.summary)}`,
  skill_read: (d) => CHAT_SESSIONS.skillRead(d.names),
  started: (d) => `已开始：${d.label}`,
  draft: (d) => `${d.title}\n\n${d.text}`,
  confirm: (d) => `${d.card.title}\n${d.card.body}`,
  asked: (d) => `${d.title}：${d.answer || "没有回答"}`,
  done: (d) => `${d.title}：${d.answer}`,
  report: (d) => [d.title, d.body].filter(Boolean).join("\n"),
  rule: (d) => d.text,
  stopped: () => "已停止",
};

// 与 AI 聊：历史、说话、答问题、待处理。对话属于这本书，换页面不变；scope 是作者此刻在哪个页面，随每句话带给后端。
export default {
  components: { AiText, ChatSessions, Composer, ErrorNotice },
  props: {
    novelId: { type: String, required: true },
    scope: { type: String, required: true },
    modifier: { type: Object, default: null },
  },
  emits: ["changed"],
  setup(props, { emit }) {
    const history = ref([]);
    const pending = ref(null); // 聊天 AI 问的那张卡
    const inbox = ref([]);
    const saying = ref(null); // 正在说的这一轮 {text, reply}
    const busy = ref(false);
    const error = ref("");
    const list = ref(null);
    let gone = false;
    onBeforeUnmount(() => (gone = true));

    const book = () => `/novels/${encodeURIComponent(props.novelId)}`;
    const base = () => `${book()}/chat/${encodeURIComponent(chatSessions.currentId)}`;
    const rows = computed(() =>
      history.value
        .map((m) => (m.role === "event" ? { ...m, text: SAID[m.event]?.(m.data) } : m))
        .filter((m) => m.text)
        .map((m, i) => ({ ...m, key: m.uuid ?? `e${i}` })),
    );
    const toBottom = () => nextTick(() => list.value && (list.value.scrollTop = list.value.scrollHeight));

    async function load() {
      const id = chatSessions.currentId;
      const cards = api("GET", `${book()}/inbox${props.scope.startsWith("card:") ? `?card=${props.scope.slice(5)}` : ""}`);
      const found = id ? await api("GET", base()) : { messages: [], pending: null, busy: false };
      if (gone || id !== chatSessions.currentId) return;
      history.value = found.messages;
      pending.value = found.pending;
      busy.value = found.busy;
      inbox.value = await cards;
      toBottom();
      if (found.busy) setTimeout(() => gone || load().catch(fail), POLL_MS);
    }
    const fail = (e) => (error.value = errorText(e));
    // 做一件事，再把对话和页面都重取
    async function run(work) {
      error.value = "";
      try {
        await work();
        await load();
        emit("changed");
        refreshSuggestions();
      } catch (e) {
        fail(e);
      }
    }
    watch(() => [props.novelId, props.scope], () => loadSessions(props.novelId).then(load).catch(fail), { immediate: true });
    watch(() => [chatSessions.currentId, chat.suggestTick], () => load().catch(fail));

    async function stream(path, body) {
      busy.value = true;
      try {
        await streamPost(path, { page_scope: props.scope, ...body }, {
          onEvent: ({ event, data }) => {
            if (event === "token" && saying.value) saying.value.reply += data.text;
            if (event === "error") error.value = data.message;
          },
        });
      } finally {
        busy.value = false;
        saying.value = null;
        await load().catch(fail);
        emit("changed");
        loadSessions(props.novelId).catch(() => {}); // 名字是后来起的
        loadNovels();
      }
    }
    async function send({ text, quote, modifier, notes }, restore) {
      error.value = "";
      saying.value = { text, reply: "" };
      toBottom();
      try {
        if (!chatSessions.currentId) await createSession(props.novelId, { startedOn: props.scope });
        markUsed(chatSessions.currentId);
        await stream(base(), {
          text,
          quote: quote ? { ref: quote.ref, text: quote.text } : undefined,
          modifier: modifier ? { ref: modifier.ref } : undefined,
          notes: notes?.map(({ label, text: note }) => ({ label, text: note })),
        });
      } catch (e) {
        saying.value = null;
        fail(e);
        restore?.(errorText(e));
      }
    }
    const answer = (key) => {
      saying.value = { text: "", reply: "" };
      return stream(`${base()}/answer`, { id: pending.value.id, key }).catch(fail);
    };
    const stop = () => api("POST", `${base()}/stop`).catch(fail);
    const act = (item, key) => run(() => api("POST", `${book()}/inbox/${encodeURIComponent(item.id)}/act`, { key }));
    // 开推卡上现成的起点、终点原样带回去
    const begin = ({ id, push }) => run(() => api("POST", `${book()}/inbox/${encodeURIComponent(id)}/act`, { key: "yes", ...(push ? { origin: push.origin ?? "", ending: push.ending ?? "", pace: push.pace ?? "", mode: push.mode ?? "ask", ...(push.steps ? { until: "steps", steps: push.steps } : {}) } : {}) }));
    const choices = (item) => [
      ...(item.options ?? (item.type === "question" ? [] : [...(item.type === "template" ? [] : [{ key: "yes", text: item.yes }]), { key: "no", text: item.no ?? "不要" }])),
      ...(item.skippable ? [{ key: "skip", text: "你来定" }] : []),
    ];
    const flip = (d) => run(() => api("POST", `${book()}/changes/${d.change_id}/${d.undone ? "redo" : "undo"}`, { confirm: true }));
    const rewind = (m) =>
      run(async () => {
        await api("POST", `${base()}/rewind`, { uuid: m.uuid });
        refillComposer(m.text, m.quote ?? null);
        await redrawPage();
      });

    // 页面替作者说的话，和页面放进来的一行
    watch(
      () => [chat.asks.length, chat.outbox.length, busy.value],
      () => {
        const mine = (m) => m.novelId === props.novelId && m.scope === props.scope;
        const posted = chat.outbox.filter(mine);
        if (posted.length) {
          history.value.push(...posted.map((m) => m.message));
          chat.outbox = chat.outbox.filter((m) => !mine(m));
        }
        const at = busy.value ? -1 : chat.asks.findIndex(mine);
        if (at < 0) return;
        const [ask] = chat.asks.splice(at, 1);
        send({ text: ask.text, modifier: props.modifier, notes: ask.notes }, ask.onRejected ?? undefined);
      },
      { immediate: true },
    );
    return { rows, pending, inbox, saying, busy, error, list, send, answer, stop, act, begin, choices, flip, rewind };
  },
  template: `
    <section class="chat" aria-label="和 AI 对话">
      <div class="chat__head"><ChatSessions :novel-id="novelId" :scope="scope" /></div>
      <div ref="list" class="chat__list" role="log">
        <template v-for="m in rows" :key="m.key">
          <div v-if="m.role === 'user'" class="turn">
            <div class="bubble bubble--me"><span v-if="m.quote" class="bubble__quote">引用 · {{ m.quote.text }}</span>{{ m.text }}</div>
            <span v-if="!busy" class="turn__acts turn__acts--me"><button type="button" class="turn__act" @click="rewind(m)">退回到这里</button></span>
          </div>
          <div v-else-if="m.role === 'assistant'" class="bubble bubble--ai bubble--md"><AiText :text="m.text" /></div>
          <div v-else class="row row--note" :class="{ 'row--undone': m.data.undone }">
            <div class="row__line">
              <span class="row__text">{{ m.text }}</span>
              <button v-if="m.event === 'confirm'" type="button" class="row__undo" @click="begin(m.data.card)">{{ m.data.card.yes }}</button>
              <button v-if="m.data.change_id" type="button" class="row__undo" @click="flip(m.data)">{{ m.data.undone ? '恢复' : '撤销' }}</button>
            </div>
          </div>
        </template>
        <div v-if="saying?.text" class="bubble bubble--me">{{ saying.text }}</div>
        <div v-if="saying || busy" class="bubble bubble--ai" role="status">{{ saying?.reply || 'AI 正在想' }}</div>
        <ErrorNotice v-if="error" :text="error" />
        <div v-if="pending && !busy" class="row">
          <p class="row__text">{{ pending.title }}</p>
          <button v-for="o in choices(pending)" :key="o.key" type="button" class="btn" :title="o.effect" @click="answer(o.key)">{{ o.text }}</button>
        </div>
        <div v-for="x in inbox" :key="x.id" class="row">
          <p class="row__text">{{ x.label }}：{{ x.title }}</p>
          <p v-if="x.body" class="row__reason">{{ x.body }}</p>
          <button v-for="o in choices(x)" :key="o.key" type="button" class="btn" :title="o.effect" @click="act(x, o.key)">{{ o.text }}</button>
        </div>
      </div>
      <Composer :modifier="modifier" :scope="scope" :busy="busy" @send="send" @stop="stop" />
    </section>`,
};
