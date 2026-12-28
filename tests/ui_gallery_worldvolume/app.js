import { computed, createApp, reactive, ref } from "vue";
import ChatPanel from "../../frontend/js/chatpanel/ChatPanel.js";
import { toEdits } from "../../frontend/js/book/edits.js";
import { hasDrafts } from "../../frontend/js/ui/drafts.js";
import TwoPane from "../../frontend/js/ui/TwoPane.js";
import { installUiScale } from "../../frontend/js/uiScale.js";
import VolumePage from "../../frontend/js/volumepage/VolumePage.js";
import WorldPage from "../../frontend/js/worldpage/WorldPage.js";
import { useShelf } from "../../frontend/js/worldtemplates/useShelf.js";
import { fakeWorld } from "./fakeWorld.js";
import { LIBRARY, manyTemplates, noTemplates, withOwn } from "./templateData.js";
import { VOLUMES } from "./volumeData.js";
import * as data from "./worldData.js";

const NO_EDITS = { ...toEdits({ data: { items: [], unread: 0, total: 0 } }), news: [] };

// 一个地址一种样子：?scene=world｜world-empty｜…。事件和请求都记在 .g-log 里，测试照它断言。
const scene = new URLSearchParams(location.search).get("scene") || "world";
window.__galleryErrors = [];
window.__galleryWarnings = [];
const lines = ref([]);
const log = (name, value) => lines.value.push(value === undefined ? name : `${name} ${JSON.stringify(value)}`);

const WORLD_SCENES = {
  world: { make: data.normal },
  "world-unwritten": { make: data.unwritten },
  "world-empty": { make: data.empty },
  "world-own": { make: data.empty, library: withOwn },
  "world-many": { make: data.empty, library: manyTemplates },
  "world-none": { make: data.empty, library: noTemplates },
  // 真的聊天栏放在右边，夹着「想写什么样的世界」那张卡：和左边是同一份模板库
  "world-ask": { make: data.empty, ask: true },
  "world-ask-blend": { make: data.unwritten, ask: true },
  "world-ask-own": { make: data.empty, library: withOwn, ask: true },
  "world-ask-none": { make: data.empty, library: noTemplates, ask: true },
  "world-ask-many": { make: data.empty, library: manyTemplates, ask: true },
  "world-crowded": { make: data.crowded },
  "world-waiting-3": { make: () => data.waiting(3) },
  "world-waiting-8": { make: () => data.waiting(8) },
  "world-waiting-30": { make: () => data.waiting(30) },
  "world-loading": { make: data.normal, loading: true },
  "world-error": { make: data.normal, loading: true, error: "读取失败：连不上本机的服务" },
};

const World = {
  components: { ChatPanel, TwoPane, WorldPage },
  setup() {
    const { loading, error, make, ask, library = () => LIBRARY } = WORLD_SCENES[scene];
    const stock = ref(library());
    const shelf = useShelf(() => stock.value);
    const templates = { byId: shelf.byId, add: (t) => (stock.value = { ...stock.value, templates: [...stock.value.templates, t] }), world: (id) => ({ ...data.normal().world, people: [], blueprint: { main: id, name: shelf.byId(id).name, one: "", mix: {}, blend: null, clashes: [] } }) };
    const { state, actions } = fakeWorld(() => ({ ...make(), chapters: make().world.last_chapter ? data.CHAPTERS : [] }), templates, log);
    const pane = ref("both");
    const shown = ref(true); // 假装切到别的页再回来
    const page = ref(null);
    window.__world = { state, page, pane, shown };
    window.__hasDrafts = hasDrafts;
    const events = Object.fromEntries(["retry", "quote", "go", "blank", "say", "place"].map((name) => [name, (...value) => log(name, value.length > 1 ? value : value[0])]));
    // 假的接线：聊天里去哪都走 goTo；用上模板以后，后端把那张卡收走
    const chat = reactive({ cards: ask && !state.world.blueprint.main ? [{ id: "w1", type: "template", title: "想写什么样的世界？" }] : [], request: null });
    const chatActions = {
      send: async (text) => log("send", text),
      async card(card, answer) {
        log("card", answer);
        if (card.type === "blend") return { yes: actions.adoptBlend, no: actions.dropBlend, own: () => actions.redoBlend(answer.text) }[answer.key]();
        if (answer.key === "yes") await actions.applyTemplate(answer.picks[0]);
        chat.cards = [];
      },
    };
    // 方案好了，聊天里夹一张卡：blend 就是页面上那一份
    const blend = computed(() => state.world.blueprint.blend);
    const cards = computed(() => (blend.value?.state === "ready" ? [{ id: "b1", type: "blend", title: [blend.value.main, ...blend.value.aids].map((t) => t.name).join(" ＋ "), work: true, blend: blend.value }] : chat.cards));
    const job = computed(() => (blend.value?.state === "running" ? { kind: "blend" } : null));
    const goTo = (target) => (log("goTo", target), page.value.open(target));
    if (ask) events.say = (text) => (log("say", text), (chat.request = { text }));
    return { state, actions, pane, page, shown, events, loading, error: error || "", shelf, ask, chat, cards, job, chatActions, goTo, NO_EDITS };
  },
  template: `
    <TwoPane v-model:open="pane" main-label="世界观"><template #main>
      <WorldPage v-if="shown" ref="page" :world="loading ? null : state.world" :error="error" :chapters="state.chapters" :shelf="shelf" :actions="actions" :closable="pane === 'both'" v-on="events" @close="pane = 'chat'" />
    </template><template #chat>
      <ChatPanel v-if="ask" :sessions="[]" :conversation="{ id: '', state: 'ready', error: '', rows: [] }" :edits="NO_EDITS" :cards="cards" :job="job" :request="chat.request" :composer="{ place: '世界观 · 蓝本', quotes: [], notes: [], handoff: { hint: '' } }" :shelf="shelf" :actions="chatActions" @go="goTo" @stop-job="actions.stopBlend" />
      <div v-else class="ui-card g-chat"></div></template></TwoPane>`,
};

const Volume = {
  components: { TwoPane, VolumePage },
  setup() {
    const state = reactive({ volume: VOLUMES[scene]?.() || null, draft: null, fresh: "" });
    const pane = ref("both");
    const shown = ref(true); // 假装切到别的页再回来
    const failing = scene === "volume-error" ? "读取失败：这一卷的文件打不开" : "";
    const answer = (name, work) => async (...args) => {
      log("请求 " + name, args.length > 1 ? args : args[0]);
      await new Promise((r) => setTimeout(r, 30));
      if (window.__fail) {
        const reason = window.__fail;
        window.__fail = "";
        throw new Error(reason);
      }
      work(...args);
    };
    const actions = {
      saveVolume: answer("saveVolume", ({ name = state.volume.name, cells = {} }) => Object.assign(state.volume, { name }, Object.fromEntries(Object.entries(cells).map(([k, text]) => [k, { text, by: "user" }])))),
      renameCard: answer("renameCard", (id, name) => (state.volume.cards.find((c) => c.id === id).name = name)),
      moveCard: answer("moveCard", (id, d) => {
        const list = state.volume.cards;
        const i = list.findIndex((c) => c.id === id);
        [list[i], list[i + d]] = [list[i + d], list[i]];
      }),
      demote: answer("demote", () => (state.volume.can_demote = false)),
    };
    window.__volume = { state, pane, shown };
    window.__hasDrafts = hasDrafts;
    const events = Object.fromEntries(["retry", "quote", "go", "add-volume", "remove-card"].map((name) => [name, (value) => log(name, value)]));
    const add = () => (log("add-card"), (state.draft = ""));
    return { state, pane, shown, failing, actions, events, add };
  },
  template: `
    <TwoPane v-model:open="pane" main-label="卷纲"><template #main>
      <VolumePage v-if="shown" :volume="state.volume" :error="failing" book="雾渡" :draft="state.draft" :fresh-id="state.fresh" :actions="actions" :closable="pane === 'both'" v-on="events" @add-card="add" @close="pane = 'chat'" />
    </template><template #chat><div class="ui-card g-chat"></div></template></TwoPane>`,
};

const VOLUME_SCENES = [...Object.keys(VOLUMES), "volume-loading", "volume-error"];
const SCENES = { ...Object.fromEntries(VOLUME_SCENES.map((name) => [name, Volume])), ...Object.fromEntries(Object.keys(WORLD_SCENES).map((name) => [name, World])) };
const app = createApp({ components: { Scene: SCENES[scene] }, setup: () => ({ lines }), template: `<div class="g-page ui-root ui-on-card"><div class="g-side"></div><Scene /><pre class="g-log">{{ lines.join('\\n') }}</pre></div>` });
app.config.errorHandler = (e) => (window.__galleryErrors.push(String(e?.stack || e)), console.error(e));
app.config.warnHandler = (message, _, trace) => window.__galleryWarnings.push(message + trace);
installUiScale();
app.mount("#app");
requestAnimationFrame(() => (window.__galleryReady = true));
