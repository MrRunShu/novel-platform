import { createApp, reactive, ref } from "vue";
import { hasDrafts } from "../../frontend/js/ui/drafts.js";
import TwoPane from "../../frontend/js/ui/TwoPane.js";
import { installUiScale } from "../../frontend/js/uiScale.js";
import VolumePage from "../../frontend/js/volumepage/VolumePage.js";
import WorldPage from "../../frontend/js/worldpage/WorldPage.js";
import { fakeWorld } from "./fakeWorld.js";
import { VOLUMES } from "./volumeData.js";
import * as data from "./worldData.js";

// 一个地址一种样子：?scene=world｜world-empty｜…。事件和请求都记在 .g-log 里，测试照它断言。
const scene = new URLSearchParams(location.search).get("scene") || "world";
window.__galleryErrors = [];
window.__galleryWarnings = [];
const lines = ref([]);
const log = (name, value) => lines.value.push(value === undefined ? name : `${name} ${JSON.stringify(value)}`);
const templates = { list: data.TEMPLATES, world: (id) => ({ ...data.normal().world, people: [], blueprint: { main: id, name: data.TEMPLATES.find((t) => t.id === id).name, one: "" } }) };

const WORLD_SCENES = {
  world: { make: data.normal },
  "world-unwritten": { make: data.unwritten },
  "world-empty": { make: data.empty },
  "world-crowded": { make: data.crowded },
  "world-loading": { make: data.normal, loading: true },
  "world-error": { make: data.normal, loading: true, error: "读取失败：连不上本机的服务" },
};

const World = {
  components: { TwoPane, WorldPage },
  setup() {
    const { loading, error, make } = WORLD_SCENES[scene];
    const { state, actions } = fakeWorld(() => ({ ...make(), chapters: make().world.last_chapter ? data.CHAPTERS : [] }), templates, log);
    const pane = ref("both");
    const shown = ref(true); // 假装切到别的页再回来
    const page = ref(null);
    window.__world = { state, page, pane, shown };
    window.__hasDrafts = hasDrafts;
    const events = Object.fromEntries(["retry", "quote", "go", "blank", "place"].map((name) => [name, (...value) => log(name, value.length > 1 ? value : value[0])]));
    return { state, actions, pane, page, shown, events, loading, error: error || "", templates: data.TEMPLATES };
  },
  template: `
    <TwoPane v-model:open="pane" main-label="世界观"><template #main>
      <WorldPage v-if="shown" ref="page" :world="loading ? null : state.world" :error="error" :chapters="state.chapters" :templates="templates" :actions="actions" :closable="pane === 'both'" v-on="events" @close="pane = 'chat'" />
    </template><template #chat><div class="ui-card g-chat"></div></template></TwoPane>`,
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
      saveVolume: answer("saveVolume", (body) => Object.entries(body).forEach(([k, v]) => (state.volume[k] = k === "name" ? v : { text: v, by: "user" }))),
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
