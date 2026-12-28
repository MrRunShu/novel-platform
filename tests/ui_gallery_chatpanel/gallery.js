// 聊天栏的演示页：每种情况一格，点了会按最简单的办法动起来；抛出来的事件记在右下角。不进正式软件。
import { createApp, reactive, ref } from "vue";
import ChatPanel from "../../frontend/js/chatpanel/ChatPanel.js";
import { useEdits } from "../../frontend/js/book/useEdits.js";
import { installUiScale } from "../../frontend/js/uiScale.js";
import { SETTINGS_CASES } from "../ui_gallery/fixtures.js";
import { CASES, REF_GROUPS, editOf, editsOf, longThread } from "./fixtures.js";

const REPLY = "看到了。来应征的惠惠是上级职业，但**只会一招**，放完就倒。\n\n1. 她一天只能放一发；\n2. 放完得有人背回去。";
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
let seq = 0;

// 假的「外面」：照接线的约定改数据。文字里带「失败」就当成没成功
function demo(name, source, note) {
  const s = reactive({ name, request: null, status: { settings: SETTINGS_CASES.full, usedTokens: 650000, compacting: false }, ...structuredClone(source) });
  s.edited = useEdits(() => ({ data: s.edits, error: "" }), () => !!s.reply);
  s.cards.filter((c) => c.type === "story").forEach((c) => (c.think = async () => (await wait(60), `AI 想的梗概 ${++seq}`)));
  const refuse = (text) => {
    if (String(text).includes("失败")) throw new Error("没有保存成功：本机服务没有响应。");
  };
  // 一个字一个字往最后一行里加
  async function stream(text, gap = 15) {
    s.reply = {};
    await wait(200);
    s.rows.push({ id: "x" + ++seq, kind: "ai", text: "", streaming: true });
    const row = s.rows.at(-1);
    for (const ch of text) {
      if (!s.reply) break;
      row.text += ch;
      await wait(gap);
    }
    row.streaming = false;
    s.reply = null;
  }
  s.stream = stream;
  // 左边动了一下：加几处；读过一遍；撤掉一处
  const put = (items, more) => (s.edits = { ...s.edits, items, total: items.length, unread: items.filter((x) => !x.read && !x.direct).length, ...more });
  s.edit = (...made) => put([...made, ...s.edits.items]);
  s.readAll = () => put(s.edits.items.map((x) => ({ ...x, read: true })), { last_batch: s.edits.items.filter((x) => !x.read && !x.direct).map((x) => x.id) });
  s.actions = {
    async undoEdit(id) {
      note("undo-edit", id);
      await wait(80);
      refuse(s.edits.items.find((x) => x.id === id).text);
      put(s.edits.items.filter((x) => x.id !== id));
    },
    async send(text) {
      note("send", text);
      await wait(60);
      refuse(text);
      s.rows.push({ id: "x" + ++seq, kind: "author", text, queued: !!s.job, can: ["rewind", "fork"] });
      if (!s.job) stream(REPLY, 40);
    },
    async row(row, action) {
      note("row", { id: row.id, action });
      await wait(120);
      refuse(row.text);
      if (action === "undo") row.undone = true;
      if (action === "rewind") s.rows.splice(s.rows.findIndex((r) => r.id === row.id));
      if (action === "retry") s.rows = s.rows.filter((r) => r.id !== row.id);
    },
    async card(card, answer) {
      note("card", { id: card.id, ...answer });
      await wait(300);
      refuse(answer.text || answer.reason || answer.body?.own || "");
      if (["redo", "turn"].includes(answer.key)) return; // AI 去想了，卡还摆着
      s.cards = s.cards.filter((c) => c.id !== card.id);
      s.rows.push({ id: "x" + ++seq, kind: "done", mark: ["no", "skip"].includes(answer.key) ? "no" : "yes", text: card.title || "继续", answer: card.options?.find((o) => o.key === answer.key)?.text || answer.text || "" });
    },
    async searchSessions(word) {
      note("search", word);
      await wait(150);
      refuse(word);
      return word === "蟾蜍" ? [{ session_id: "b", title: "魔剑归谁", uuid: s.rows[0]?.id || "", role: "user", text: "巨型蟾蜍那一段，能不能写得再狼狈一点" }] : [];
    },
    async renameSession(id, title) {
      note("rename", { id, title });
      await wait(60);
      refuse(title);
      s.sessions.find((x) => x.id === id).title = title;
    },
    async removeSession(id) {
      note("remove", id);
      await wait(60);
      refuse(window.__failRemove ? "失败" : "");
      s.sessions = s.sessions.filter((x) => x.id !== id);
    },
  };
  s.openSession = async ({ id, row }) => {
    note("open-session", { id, row });
    s.sessionId = id;
    s.state = "loading";
    if (row) s.request = { row };
    await wait(150);
    s.state = "ready";
  };
  s.conversation = () => ({ id: s.sessionId, state: s.state, error: s.error, rows: s.rows });
  return s;
}

const App = {
  components: { ChatPanel },
  setup() {
    const only = new URLSearchParams(location.search).get("case");
    const log = ref([]);
    const note = (what, payload) => (log.value = [...log.value, what + (payload === undefined ? "" : " " + JSON.stringify(payload))].slice(-6));
    const cases = Object.entries(CASES).filter(([name]) => !only || name === only).map(([name, c]) => demo(name, c, note));
    window.__cases = Object.fromEntries(cases.map((c) => [c.name, c]));
    Object.assign(window, { __editOf: editOf, __editsOf: editsOf });
    window.__longThread = longThread;
    return { REF_GROUPS, cases, log, note };
  },
  template: `
    <main class="ui-root ui-on-card g-page">
      <h1>聊天栏</h1>
      <div class="g-row">
        <div v-for="c in cases" :key="c.name" class="g-case" :data-case="c.name"><h3>{{ c.title }}</h3>
          <div class="g-chat g-box" :class="{ 'g-chat--wide': c.wide, 'ui-two__chat--wide': c.wide, 'g-chat--narrow': c.narrow }">
            <ChatPanel :sessions="c.sessions" :conversation="c.conversation()" :reply="c.reply" :job="c.job" :cards="c.cards" :composer="c.composer" :step="c.step" :unsure="c.unsure" :edits="c.edited" :next="c.next" :status="c.status" :ref-groups="c.refGroups" :request="c.request" closable :actions="c.actions"
                       @close="note('close')" @need-refs="note('need-refs'); c.refGroups = REF_GROUPS" @go="note('go', $event)" @look="note('look', $event)" @inbox="note('inbox')" @reload="note('reload')" @open-session="c.openSession" @new-session="note('new-session')"
                       @stop-reply="note('stop-reply'); c.reply = null" @stop-job="note('stop-job'); c.job = null" @next="note('next')" @handoff="note('handoff')" @only-notes="note('only-notes')"
                       @drop-note="note('drop-note', $event); c.composer.notes = c.composer.notes.filter((n) => n.id !== $event)"
                       @drop-quote="note('drop-quote', $event); c.composer.quotes = c.composer.quotes.filter((q) => q.id !== $event)"
                       @model="note('model', $event)" @effort="note('effort', $event)" @more="note('more')" @fill-context="note('fill-context')" @compact="note('compact')" />
          </div></div>
      </div>
      <pre class="g-log">{{ log.join("\\n") }}</pre>
    </main>`,
};

window.__galleryErrors = [];
window.__galleryWarnings = [];
installUiScale();
const app = createApp(App);
app.config.errorHandler = (e) => window.__galleryErrors.push(`Vue 报错：${e.message}`);
app.config.warnHandler = (msg) => window.__galleryWarnings.push(`Vue 警告：${msg}`);
app.mount("#app");
window.__galleryReady = true;
