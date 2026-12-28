// 故事卡页剧情路线图的演示页：每种情况摆一个，数据是写死的。只用来看效果和跑检查，不进正式软件。
// 组件往外说的动作记在右下角那块黑底的小字里；「写完一章」「定好一张」两个按钮让人看它自己会怎么动。
import { createApp, nextTick, onMounted, reactive, ref } from "vue";
import StageRoute from "../../frontend/js/route/StageRoute.js";
import { installUiScale } from "../../frontend/js/uiScale.js";
import { CASES, reviewOf, routeOf } from "./fixtures.js";

const query = new URLSearchParams(location.search);
const WIDTH = Number(query.get("width")) || 1094; // 1600 宽窗口里、聊天开着时路线图的宽

const App = {
  components: { StageRoute },
  setup() {
    const only = query.get("case");
    const log = ref([]);
    const note = (who, name, payload) => (log.value = [...log.value, who + " " + name + " " + JSON.stringify(payload)].slice(-6));
    const scenes = Object.entries(CASES)
      .filter(([name]) => !only || only === name)
      .map(([name, c]) => reactive({ name, size: "big", lines: [], writing: "", reading: "", draft: null, finished: false, reviews: null, tips: [], ...c }));
    const maps = {};
    onMounted(async () => {
      for (const s of scenes) if (s.open) maps[s.name].setOpen(s.open);
      await nextTick();
      window.__maps = maps;
      window.__scenes = Object.fromEntries(scenes.map((s) => [s.name, s])); // 检查脚本照后台来的样子一步一步换 reviews
      window.__reviewOf = reviewOf;
    });
    const story = {
      settle(s) {
        s.route = routeOf({ done: 0, stages: 1 });
        s.draft = null;
      },
      start(s) {
        s.route = routeOf({ done: 26, stages: 3, extra: [{ status: "partial" }] });
        Object.assign(s, { draft: null, writing: "c27" });
      },
      finish(s) {
        s.route = routeOf({ done: 27, stages: 3 });
        s.writing = "";
      },
    };
    const stop = async (who, id) => note(who, "stop-review", id);
    const keep = (name) => (el) => (maps[name] = el);
    return { scenes, note, stop, log, keep, story, WIDTH };
  },
  template: `
  <div class="ui-root ui-on-card g-page">
    <h1>剧情路线图演示页</h1>
    <div v-for="s in scenes" :key="s.name" class="g-case" :data-case="s.name"><h3>{{ s.title }}（{{ s.name }}）</h3>
      <div v-if="s.name === 'draft' || s.name === 'open3'" class="g-row">
        <button v-if="s.name === 'draft'" type="button" class="ui-b2 ui-b2--s" data-act="settle" @click="story.settle(s)">演示：定好这一张</button>
        <template v-else><button type="button" class="ui-b2 ui-b2--s" data-act="start" @click="story.start(s)">演示：开始写第 27 章</button><button type="button" class="ui-b2 ui-b2--s" data-act="finish" @click="story.finish(s)">演示：写完了</button></template></div>
      <div :style="{ width: WIDTH + 'px' }">
        <StageRoute :ref="keep(s.name)" v-model:size="s.size" :route="s.route" :premise="s.premise" :lines="s.lines" :writing="s.writing" :reading="s.reading" :draft="s.draft" :finished="s.finished" :reviews="s.reviews" :tips="s.tips" :stop-review="(id) => stop(s.name, id)" @review="note(s.name, 'review', $event)" @tip="note(s.name, 'tip', $event)"
                    @read="note(s.name, 'read', $event)" @next="note(s.name, 'next', $event)" @suggest-turn="note(s.name, 'suggest-turn', $event)" @revise="note(s.name, 'revise', $event)" @discuss="note(s.name, 'discuss', $event)" />
      </div>
    </div>
    <pre class="g-log" aria-hidden="true">{{ log.join('\\n') }}</pre>
  </div>`,
};

if (!query.has("plain")) installUiScale();
const app = createApp(App);
app.config.errorHandler = (error) => {
  // 组件里抛的错要让检查脚本看得见
  console.error(error);
  window.__galleryErrors = [...(window.__galleryErrors || []), String(error)];
};
app.config.warnHandler = (message) => {
  window.__galleryWarnings = [...(window.__galleryWarnings || []), message];
};
app.mount("#app");
window.__galleryReady = true;
