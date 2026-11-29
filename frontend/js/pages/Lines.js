import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import ChatPanel from "../components/ChatPanel.js";
import ConfirmDialog from "../components/ConfirmDialog.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import Icon from "../components/Icon.js";
import LineDetail from "../components/lines/LineDetail.js";
import LineTrack from "../components/lines/LineTrack.js";
import PageFrame from "../components/PageFrame.js";
import PendingActions from "../components/PendingActions.js";
import LineRole from "../components/lines/LineRole.js";
import { api, errorText } from "../api.js";
import { LINES } from "../labels.js";
import { lineVars } from "../lines/lineColors.js";
import { latestOnly } from "../latest.js";
import { linesPath, overviewRoute } from "../nodes.js";
import { novels } from "../stores/novel.js";

const STEP = 0.09; // 进页动画里每一行比上一行晚多少秒开始

// 进页动画（细线从左描出、节点点亮）只在这一页第一次出现时播；之后在列表和展开之间来回不再重播
let introPlayed = false;

// 线库页：全书的线。列表（没完的／已收的折起）、搜索、双击一行就地展开；待确认的新线候选在列表里，待确认的记录在展开的线里。
// 展开的是哪条线记在地址的 ?open= 上，所以"同时属于 X ›"这种跳转、浏览器的后退都是正常的换地址。
export default {
  components: { ChatPanel, ConfirmDialog, CrumbBar, ErrorNotice, Icon, LineDetail, LineTrack, PageFrame, PendingActions, LineRole },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const list = ref(null);
    const detail = ref(null);
    const error = ref("");
    const q = ref("");
    const closedOpen = ref(false);
    const adding = ref(null); // {name, role, error, busy}：新增一条线的对话框
    const intro = !introPlayed;
    introPlayed = true;

    const id = computed(() => route.params.id);
    const openId = computed(() => String(route.query.open ?? ""));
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
        if (openId.value && !one) return void router.replace(linesPath(id.value));
        [list.value, detail.value] = [rows, one];
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch([id, openId], () => (id.value ? load() : null), { immediate: true });
    watch(id, () => (list.value = detail.value = null));

    const kw = computed(() => q.value.trim());
    const confirmed = computed(() => (list.value ?? []).filter((l) => l.state === ""));
    // 搜线名和相关人物
    const hit = (l) => !kw.value || l.name.includes(kw.value) || l.people.some((p) => p.name.includes(kw.value));
    const candidates = computed(() => (list.value ?? []).filter((l) => l.state !== "" && hit(l)));
    const rowsOf = (open) =>
      confirmed.value
        .filter((l) => l.open === open && hit(l))
        .map((l) => ({ ...l, vars: lineVars(l.serial), people: l.people.map((p) => p.name).join("、") }));
    const openRows = computed(() => rowsOf(true).map((r, i) => ({ ...r, delay: i * STEP })));
    const closedRows = computed(() => rowsOf(false).map((r, i) => ({ ...r, delay: (openRows.value.length + i) * STEP })));
    const openCount = computed(() => confirmed.value.filter((l) => l.open).length);
    const current = computed(() => (openId.value && list.value ? list.value.find((l) => l.id === openId.value) : null));

    // 搜索时命中的已收线直接展开，不用先点开折叠
    const closedShown = computed(() => closedOpen.value || !!kw.value);
    const open = (lineId) => router.push(linesPath(id.value, lineId));
    const back = () => router.push(linesPath(id.value));

    async function addLine() {
      const form = adding.value;
      if (!form.name.trim() || form.busy) return;
      form.busy = true;
      form.error = "";
      try {
        await api("POST", `${base()}/lines`, { name: form.name.trim(), role: form.role.trim() });
        adding.value = null;
        await load();
      } catch (e) {
        form.error = errorText(e);
        form.busy = false;
      }
    }

    const crumbs = computed(() => {
      if (!list.value) return null;
      const book = { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) };
      const here = linesPath(id.value);
      return detail.value ? [book, { text: LINES.line, to: here }, { text: detail.value.name }] : [book, { text: LINES.line }];
    });
    // 聊天里"引用"和这次说的话针对哪条线；线库本身没有对应的对象
    const modifier = computed(() => (detail.value ? { ref: `line:${detail.value.id}`, label: `${LINES.line} · ${detail.value.name}` } : null));

    return {
      id, list, detail, error, q, kw, closedOpen, closedShown, adding, intro, openId, current, openRows, closedRows, candidates, openCount, confirmed,
      crumbs, modifier, load, open, back, addLine, LINES,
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

        <div v-else class="lines" :class="{ 'lines--intro': intro }">
          <div class="lines__head">
            <h1 class="lines__title">{{ LINES.line }}</h1>
            <span class="lines__sum">{{ LINES.summary(confirmed.length, openCount, confirmed.length - openCount) }}</span>
          </div>
          <label class="lines__search"><Icon name="search" :size="18" /><input v-model="q" type="text" :placeholder="LINES.search" :aria-label="LINES.search"></label>

          <section class="lines__sec">
            <div class="lsec__head"><h2 class="lsec__title">{{ LINES.openTitle }}</h2><span class="lsec__hint">{{ LINES.count(openRows.length) }}</span></div>
            <div v-for="r in openRows" :key="r.id" class="lrow" :style="r.vars" tabindex="0" role="button" :aria-label="LINES.openRow(r.name)" @dblclick="open(r.id)" @keydown.enter.self="open(r.id)">
              <span class="lrow__main">
                <span class="lrow__head"><span class="lrow__tag" aria-hidden="true"></span><span class="lrow__name">{{ r.name }}</span></span>
                <span class="lrow__role">{{ r.role }}</span>
                <span class="lrow__people">{{ LINES.people(r.people) }}</span>
              </span>
              <LineTrack class="lrow__track" :kinds="r.recent_kinds" :delay="r.delay" />
              <span class="lrow__side">
                <span class="lrow__count">{{ LINES.records(r.record_count) }}</span>
                <span v-if="r.last_place" class="lrow__where">{{ LINES.recent(r.last_place.vol_no, r.last_place.chap_no) }}</span>
              </span>
            </div>
            <p v-if="!openRows.length && kw" class="lines__none">{{ LINES.noOpenMatch(kw) }}</p>

            <div v-for="c in candidates" :key="c.id" class="lcand">
              <span class="lcand__main">
                <span class="lcand__head"><span class="lcand__name" :title="c.name">{{ c.name }}</span><span class="lcand__badge">{{ LINES.candidate }}</span></span>
                <LineRole class="lcand__role" :novel-id="id" :line-id="c.id" :value="c.role" @saved="load" />
                <span class="lcand__ai">{{ LINES.aiProposed }}</span>
              </span>
              <PendingActions :novel-id="id" :obj-id="c.id" @done="load" />
            </div>

            <button type="button" class="lines__add lit" @click="adding = { name: '', role: '', error: '', busy: false }"><span class="lines__plus" aria-hidden="true">＋</span>{{ LINES.add }}</button>
          </section>

          <section v-if="closedRows.length || !kw" class="lines__sec">
            <button type="button" class="lines__fold lit" :aria-expanded="closedShown" @click="closedOpen = !closedOpen">
              <Icon name="next" :size="18" :stroke="2.2" class="lines__chev" :class="{ 'lines__chev--open': closedShown }" />
              <span class="lsec__title">{{ LINES.closedTitle }}</span><span class="lsec__hint">{{ LINES.count(closedRows.length) }}</span>
            </button>
            <template v-if="closedShown">
              <div v-for="r in closedRows" :key="r.id" class="lrow lrow--closed" :style="r.vars" tabindex="0" role="button" :aria-label="LINES.openRow(r.name)" @dblclick="open(r.id)" @keydown.enter.self="open(r.id)">
                <span class="lrow__main">
                  <span class="lrow__head"><span class="lrow__tag" aria-hidden="true"></span><span class="lrow__name">{{ r.name }}</span></span>
                  <span class="lrow__role">{{ r.role }}</span>
                  <span class="lrow__people">{{ LINES.people(r.people) }}</span>
                </span>
                <LineTrack class="lrow__track" :kinds="r.recent_kinds" closed :delay="r.delay" />
                <span class="lrow__side">
                  <span class="lrow__count">{{ LINES.records(r.record_count) }}</span>
                  <span v-if="r.last_place" class="lrow__where">{{ LINES.recent(r.last_place.vol_no, r.last_place.chap_no) }}</span>
                </span>
              </div>
            </template>
          </section>
        </div>
      </PageFrame>

      <ConfirmDialog v-if="adding" :title="LINES.add" :confirm-label="LINES.addOk" :busy="adding.busy || !adding.name.trim()" :error="adding.error" @confirm="addLine" @cancel="adding = null">
        <input v-model="adding.name" class="pk__in pk__in--name" type="text" :placeholder="LINES.addName" :aria-label="LINES.addName" maxlength="60" autofocus>
        <input v-model="adding.role" class="pk__in" type="text" :placeholder="LINES.addRole" :aria-label="LINES.addRole" maxlength="500">
      </ConfirmDialog>
    </div>`,
};
