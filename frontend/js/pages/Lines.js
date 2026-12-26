import { computed, ref, watch } from "vue";
import { useRoute } from "vue-router";
import ChatPanel from "../components/ChatPanel.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import LineRole from "../components/lines/LineRole.js";
import PageFrame from "../components/PageFrame.js";
import PendingActions from "../components/PendingActions.js";
import { api, errorText } from "../api.js";
import { LINES } from "../labels.js";
import { latestOnly } from "../latest.js";
import { lineVars } from "../lines/lineColors.js";
import { overviewRoute } from "../nodes.js";
import { novels } from "../stores/novel.js";

// 线库页：待确认的新线、每条线和归它的步、伏笔。
export default {
  components: { ChatPanel, CrumbBar, ErrorNotice, LineRole, PageFrame, PendingActions },
  setup() {
    const route = useRoute();
    const data = ref(null);
    const error = ref("");
    const id = computed(() => route.params.id);
    const base = () => `/novels/${encodeURIComponent(id.value)}`;

    const beginLoad = latestOnly();
    async function load() {
      const isLatest = beginLoad();
      error.value = "";
      try {
        const got = await api("GET", base() + "/lines");
        if (isLatest()) data.value = got;
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch(id, () => {
      data.value = null;
      if (id.value) load();
    }, { immediate: true });

    async function run(method, path, body) {
      try {
        await api(method, base() + path, body);
        await load();
      } catch (e) {
        error.value = errorText(e);
      }
    }
    const crumbs = computed(() => {
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) };
      return data.value ? [book, { text: LINES.library }] : null;
    });
    return { id, data, error, crumbs, load, run, lineVars, L: LINES };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />
      <PageFrame kind="lines" no-toc :loading="!data && !error">
        <template #chat><ChatPanel :novel-id="id" scope="world" @changed="load" /></template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!data" class="page__hint">{{ L.loading }}</p>
        <div v-else class="lines">
          <h1 class="lines__title">{{ L.card }}</h1>
          <div v-for="x in data.pending" :key="x.id" class="pitem">
            <span class="pitem__main"><span class="serif pitem__name">{{ x.name }}</span><LineRole :novel-id="id" :line-id="x.id" :value="x.intro" @saved="load" /></span>
            <PendingActions :novel-id="id" :obj-id="x.id" @done="load" />
          </div>
          <p v-if="!data.lines.length" class="page__hint">{{ L.none }}</p>
          <section v-for="x in data.lines" :key="x.id" class="pitem" :style="lineVars(x.serial)">
            <span class="pitem__main">
              <span class="pitem__head"><span class="lines-card__dot"></span><span class="serif pitem__name">{{ x.name }}</span><span v-if="x.closed" class="pitem__tag">{{ L.closed }}</span></span>
              <LineRole :novel-id="id" :line-id="x.id" :value="x.intro" @saved="load" />
              <span v-for="p in x.steps" :key="p.id" class="pitem__text">{{ L.step(p) }}</span>
            </span>
            <button type="button" class="soft-btn" @click="run('DELETE', '/lines/' + x.id)">{{ L.remove }}</button>
          </section>
          <h2 class="lines__title">{{ L.seeds }}</h2>
          <p v-if="!data.seeds.length" class="page__hint">{{ L.noSeeds }}</p>
          <p v-for="x in data.seeds" :key="x.id" class="pitem__text">{{ L.seed(x) }}</p>
        </div>
      </PageFrame>
    </div>`,
};
