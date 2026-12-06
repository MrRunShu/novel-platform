import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import ChatPanel from "../components/ChatPanel.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import Icon from "../components/Icon.js";
import LineDetail from "../components/lines/LineDetail.js";
import LineList from "../components/lines/LineList.js";
import LineStages from "../components/lines/LineStages.js";
import PageFrame from "../components/PageFrame.js";
import SeedList from "../components/lines/SeedList.js";
import { api, errorText } from "../api.js";
import { LINES } from "../labels.js";
import { latestOnly } from "../latest.js";
import { linesPath, overviewRoute } from "../nodes.js";
import { novels } from "../stores/novel.js";

const VIEWS = ["list", "stage", "seed"];

// 进页动画（细线从左描出、节点点亮）只在这一页第一次出现时播；之后在列表和展开之间来回不再重播
let introPlayed = false;

// 线库页：全书的线，三种看法：列表（没完的／已收的折起、搜索、双击一行就地展开）、阶段（线 × 阶段的表）、伏笔（全书伏笔一行一笔）。
// 待确认的新线候选在列表里，待确认的记录在展开的线里。看法记在地址的 ?view=list|stage|seed 上，展开的是哪条线记在 ?open= 上，
// 所以"同时属于 X ›"这种跳转、浏览器的后退都是正常的换地址。
export default {
  components: { ChatPanel, CrumbBar, ErrorNotice, Icon, LineDetail, LineList, LineStages, PageFrame, SeedList },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const list = ref(null);
    const detail = ref(null);
    const error = ref("");
    const version = ref(0); // 每次重取加一：阶段、伏笔两种看法自己取数据，靠它知道要重取
    const intro = !introPlayed;
    introPlayed = true;

    const id = computed(() => route.params.id);
    const openId = computed(() => String(route.query.open ?? ""));
    const view = computed(() => (VIEWS.includes(route.query.view) ? route.query.view : "list"));
    // 地址里本来就带着 ?view= 的，展开一条线再回来还是那一种看法
    const keepView = () => (route.query.view ? { view: view.value } : {});
    const setView = (v) => view.value !== v && router.push(linesPath(id.value, "", { view: v }));
    const base = () => `/novels/${encodeURIComponent(id.value)}`;

    const beginLoad = latestOnly(); // 换书、连着改几处时只采用最新一次的结果
    async function load() {
      const isLatest = beginLoad();
      error.value = "";
      try {
        const [rows, one] = await Promise.all([
          api("GET", `${base()}/lines`),
          openId.value ? api("GET", `${base()}/lines/${encodeURIComponent(openId.value)}`).catch((e) => (e.status === 404 || e.status === 400 ? null : Promise.reject(e))) : null,
        ]);
        if (!isLatest()) return;
        // 地址里的线没了（并入、删除后的旧链接）：回列表
        if (openId.value && !one) return void router.replace(linesPath(id.value, "", keepView()));
        [list.value, detail.value] = [rows, one];
        version.value++;
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch([id, openId], () => (id.value ? load() : null), { immediate: true });
    watch(id, () => (list.value = detail.value = null));

    const confirmed = computed(() => (list.value ?? []).filter((l) => l.state === ""));
    const openCount = computed(() => confirmed.value.filter((l) => l.open).length);
    const current = computed(() => (openId.value && list.value ? list.value.find((l) => l.id === openId.value) : null));

    const open = (lineId) => router.push(linesPath(id.value, lineId, keepView()));
    const back = () => router.push(linesPath(id.value, "", keepView()));

    const crumbs = computed(() => {
      if (!list.value) return null;
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) };
      const here = linesPath(id.value, "", keepView());
      return detail.value ? [book, { text: LINES.line, to: here }, { text: detail.value.name }] : [book, { text: LINES.line }];
    });
    // 聊天里"引用"和这次说的话针对哪条线；线库本身没有对应的对象
    const modifier = computed(() => (detail.value ? { ref: `line:${detail.value.id}`, label: `${LINES.line} · ${detail.value.name}` } : null));

    return {
      id, list, detail, error, intro, openId, view, version, current, openCount, confirmed,
      crumbs, modifier, load, open, back, setView, LINES, VIEWS,
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />

      <PageFrame kind="lines" no-toc :loading="!list && !error">
        <template #chat>
          <ChatPanel :novel-id="id" scope="world" :modifier="modifier" @changed="load" />
        </template>

        <ErrorNotice v-if="error" :text="error" @retry="load" />
        <p v-else-if="!list" class="page__hint">{{ LINES.loading }}</p>

        <div v-else-if="detail" class="lines">
          <button type="button" class="lines__back" :aria-label="LINES.back" @click="back"><Icon name="back" :size="20" :stroke="2.2" /></button>
          <LineDetail :key="detail.id" :novel-id="id" :line="detail" :people="current?.people ?? []" :lines="list" @changed="load" @open-line="open" @back="back" />
        </div>

        <div v-else class="lines" :class="{ 'lines--intro': intro && view === 'list' }">
          <div class="lines__head">
            <h1 class="lines__title">{{ LINES.line }}</h1>
            <span class="lview" role="group" :aria-label="LINES.views.aria">
              <button v-for="v in VIEWS" :key="v" type="button" class="lview__btn" :class="{ 'lview__btn--on': view === v }" :aria-pressed="view === v" @click="setView(v)">{{ LINES.views[v] }}</button>
            </span>
            <span class="lines__sum">{{ LINES.summary(confirmed.length, openCount, confirmed.length - openCount) }}</span>
          </div>
          <LineList v-if="view === 'list'" :novel-id="id" :lines="list" @open="open" @changed="load" />
          <LineStages v-else-if="view === 'stage'" :novel-id="id" :tick="version" />
          <SeedList v-else :novel-id="id" :tick="version" />
        </div>
      </PageFrame>
    </div>`,
};
