import { computed, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api, errorText } from "../api.js";
import ChatPanel from "../components/ChatPanel.js";
import ConfirmDialog from "../components/ConfirmDialog.js";
import CrumbBar from "../components/CrumbBar.js";
import ErrorNotice from "../components/ErrorNotice.js";
import InPlaceText from "../components/InPlaceText.js";
import ChapterPending from "../components/lines/ChapterPending.js";
import NameForm from "../components/NameForm.js";
import PageFrame from "../components/PageFrame.js";
import { useBusyAction } from "../busyAction.js";
import { CARD_PAGE, LABELS } from "../labels.js";
import { latestOnly } from "../latest.js";
import { IDEA_MAX, cardRoute, overviewRoute, volumePath } from "../nodes.js";
import { cardJob, dismissJob, liveOf, resumeJob, startWrite, stopJob, useBookJobs } from "../stores/jobs.js";
import { novels } from "../stores/novel.js";

const enc = encodeURIComponent;
const STEP_CELLS = ["event", "choice", "result"];

// 故事卡页，只有最少的几样：看步、改步，看章、改章纲，分章，写。路由没有 :card 时是新建。
// 地址里的 chapter=new（聊天、总览点「写」过来）是开始写下一章的指令，idea 是这一章的要求。
export default {
  components: { ChapterPending, ChatPanel, ConfirmDialog, CrumbBar, ErrorNotice, InPlaceText, NameForm, PageFrame },
  setup() {
    const route = useRoute();
    const router = useRouter();
    const id = computed(() => route.params.id);
    const cardId = computed(() => route.params.card);
    const book = () => `/novels/${enc(id.value)}`;
    const base = () => `${book()}/cards/${enc(cardId.value)}`;

    // ---- 数据 ----
    const card = ref(null);
    const steps = ref([]);
    const chapters = ref([]); // 章表，正文和章名从章列表来，写哪几步从路线图来
    const plan = ref(null); // 没处理完的分章方案
    const error = ref("");
    const begin = latestOnly();
    async function load() {
      if (!cardId.value) return;
      const isLatest = begin();
      try {
        const paths = ["", "/route", "/chapters", "/chapter-plan"];
        const [c, found, list, waiting] = await Promise.all(paths.map((p) => api("GET", base() + p)));
        if (!isLatest()) return;
        const number = Object.fromEntries(found.steps.map((s) => [s.id, s.n]));
        const from = Object.fromEntries(found.chapters.map((x) => [x.id, x.step_ids.map((s) => number[s])]));
        [card.value, steps.value, plan.value, error.value] = [c, found.steps, waiting, ""];
        chapters.value = list.map((x) => ({ ...x, steps: from[x.id] ?? [] }));
        api("POST", base() + "/seen").catch(() => {});
      } catch (e) {
        if (isLatest()) error.value = errorText(e);
      }
    }
    watch(cardId, () => ((card.value = plan.value = null), load()), { immediate: true });

    // ---- 正在干的活 ----
    useBookJobs(() => id.value);
    const job = computed(() => cardJob(cardId.value));
    const running = computed(() => ["running", "waiting"].includes(job.value?.state));
    const broken = computed(() => ["stopped", "failed", "interrupted"].includes(job.value?.state));
    const live = computed(() => (running.value ? liveOf(job.value) : null));
    watch(() => [job.value?.id, job.value?.state, job.value?.detail.wrote], load);

    const { busy, error: actionError, run } = useBusyAction();
    const act = (method, path, body) => run(async () => (await api(method, base() + path, body), await load()));
    const writeItems = (items, rest = false) => run(async () => (await startWrite(id.value, cardId.value, items, rest), await load()));
    const write = (chapter, mode) => writeItems([{ mode, chapter_id: chapter.id }]);
    const next = computed(() => chapters.value.find((c) => c.status !== "done"));
    watch(
      [() => route.query.chapter, card],
      ([wanted, ready]) => {
        if (wanted !== "new" || !ready) return;
        const idea = String(route.query.idea ?? "").slice(0, IDEA_MAX);
        router.replace({ path: route.path });
        if (!running.value) writeItems([{ mode: "new", idea }]);
      },
      { immediate: true },
    );

    // ---- 作者改 ----
    const save = async (method, path, body) => (await api(method, base() + path, body), await load());
    const ask = ref("");
    const reason = ref("");
    const removing = ref(null);
    async function split() {
      await act("POST", "/chapter-plan", { ask: ask.value });
      if (!actionError.value) ask.value = "";
    }
    async function reject() {
      await act("POST", "/chapter-plan/reject", { reason: reason.value });
      if (!actionError.value) reason.value = "";
    }
    async function remove() {
      await act("DELETE", `/chapters/${enc(removing.value.id)}`);
      if (!actionError.value) removing.value = null;
    }
    async function create(name, story) {
      const body = [`# ${name}`, story.trim() && `## 核心\n\n${story.trim()}`].filter(Boolean).join("\n\n");
      const made = await api("POST", `${book()}/cards`, { body, volume_id: route.query.volume || null });
      router.replace(cardRoute(id.value, made.id));
    }

    const volume = computed(() => (cardId.value ? card.value?.volume_id : route.query.volume) ?? "");
    const leave = () => router.push(volume.value ? volumePath(id.value, volume.value) : overviewRoute(id.value));
    const crumbs = computed(() => [
      { text: novels.list.find((b) => b.novel_id === id.value)?.title ?? "", to: overviewRoute(id.value) },
      { text: card.value?.title ?? LABELS.newCard.title },
    ]);
    onBeforeUnmount(begin); // 离开以后晚到的结果不再写进来

    return {
      T: CARD_PAGE, NC: LABELS.newCard, STEP_CELLS, id, cardId, base, card, steps, chapters, plan, error, load, job, running, broken, live,
      busy, actionError, act, write, writeItems, next, save, ask, split, reason, reject, removing, remove, create, volume, leave, crumbs,
      stop: () => stopJob(id.value, job.value.id),
      resume: () => run(() => resumeJob(id.value, job.value.id)),
      dismiss: () => dismissJob(id.value, job.value.id),
    };
  },
  template: `
    <div class="node">
      <CrumbBar :crumbs="crumbs" />
      <PageFrame kind="card" no-toc :no-chat="!cardId">
        <template v-if="cardId" #chat>
          <ChatPanel :novel-id="id" :scope="'card:' + cardId" :modifier="card && { ref: 'card:' + cardId, label: card.title }" suggest :suggest-volume="volume" @changed="load" @leave="leave" />
        </template>

        <section v-if="!cardId" class="new-card">
          <h1 class="doc-head__title doc-head__title--ui">{{ NC.title }}</h1>
          <NameForm :name-placeholder="NC.name" :body-placeholder="NC.story" :submit-label="NC.create" :submit="create" @cancel="leave" />
        </section>
        <ErrorNotice v-else-if="error" :text="error" @retry="load" />
        <p v-else-if="!card" class="page__hint">{{ T.loading }}</p>

        <div v-else class="plain-card">
          <h1 class="doc-head__title doc-head__title--ui">{{ card.title }}</h1>
          <InPlaceText :value="card.body" :label="T.outline" :max="20000" :save="(body) => save('PUT', '', { body })" />

          <ErrorNotice v-if="actionError" :text="actionError" />
          <p v-if="running" class="plain-card__bar" role="status">{{ T.running(job) }}<button type="button" class="soft-btn" @click="stop">{{ T.stop }}</button></p>
          <p v-else-if="broken" class="plain-card__bar" role="status">{{ T.broken(job) }}<button type="button" class="soft-btn" :disabled="busy" @click="resume">{{ T.resume }}</button><button type="button" class="soft-btn" @click="dismiss">{{ T.dismiss }}</button></p>

          <div v-else-if="job?.detail.summary" role="status"><p>{{ job.detail.summary }}</p><p v-for="note in job.detail.notes" :key="note" class="page__hint">{{ note }}</p></div>

          <h2>{{ T.steps }}</h2>
          <ol class="plain-card__steps">
            <li v-for="s in steps" :key="s.id">
              <div v-for="cell in STEP_CELLS" :key="cell" class="plain-card__cell">
                <span class="page__hint">{{ T.cells[cell] }}</span>
                <InPlaceText :value="s[cell]" :label="T.cells[cell]" :placeholder="T.empty" :max="2000" :save="(text) => save('PUT', '/steps/' + s.id, { [cell]: text })" />
              </div>
              <button type="button" class="soft-btn" :disabled="busy || running" @click="act('DELETE', '/steps/' + s.id)">{{ T.remove }}</button>
            </li>
          </ol>
          <button type="button" class="soft-btn" :disabled="busy || running" @click="act('POST', '/steps', {})">{{ T.addStep }}</button>

          <h2>{{ T.chapters }}</h2>
          <section v-if="plan?.state === 'ready'" class="plain-card__plan" :aria-label="T.plan">
            <h3>{{ T.planTitle(plan) }}</h3>
            <p v-if="plan.stale" class="form-error">{{ T.stale }}</p>
            <p v-for="note in plan.notes" :key="note" class="page__hint">{{ note }}</p>
            <div v-for="(c, i) in plan.chapters" :key="i"><h4>{{ c.title }} · {{ T.span([c.first, c.last]) }}</h4><p>{{ c.story }}</p></div>
            <input v-model="reason" class="field-input" type="text" maxlength="2000" :placeholder="T.reason" :aria-label="T.reason">
            <button type="button" class="soft-btn soft-btn--deep" :disabled="busy || running || plan.stale" @click="act('POST', '/chapter-plan/accept')">{{ T.accept }}</button>
            <button type="button" class="soft-btn" :disabled="busy || running" @click="reject">{{ T.reject }}</button>
          </section>

          <article v-for="c in chapters" :key="c.id" class="plain-card__chapter">
            <div class="plain-card__head">
              <span>{{ T.no(c.position) }}</span>
              <InPlaceText :value="c.title" :label="T.title" :placeholder="T.untitled" :max="60" :save="(title) => save('PUT', '/chapters/' + c.id + '/outline', { title })" />
              <span class="pill-tag">{{ T.status[c.status] }}</span>
              <span v-if="c.steps.length" class="page__hint">{{ T.span(c.steps) }}</span>
              <span v-if="c.out_of_date" class="pill-tag pill-tag--osm">{{ T.outOfDate }}</span>
            </div>
            <InPlaceText :value="c.story" :label="T.story" :placeholder="T.storyHolder" :max="2000" :save="(story) => save('PUT', '/chapters/' + c.id + '/outline', { story })" />
            <p v-if="live && live.chapter_id === c.id" class="plain-card__body">{{ live.text }}</p>
            <details v-else-if="c.body"><summary>{{ T.body }}</summary><p class="plain-card__body">{{ c.body }}</p></details>
            <ChapterPending v-if="c.status === 'done'" :novel-id="id" :url="base() + '/chapters/' + c.id + '/proposals'" :update-error="c.update_error" :retry-url="base() + '/chapters/' + c.id + '/update/retry'" @changed="load" />
            <button v-if="c.id === next?.id" type="button" class="soft-btn soft-btn--deep" :disabled="busy || running" @click="write(c, 'new')">{{ c.status === 'partial' ? T.goOn : T.write }}</button>
            <button v-if="c.status !== 'planned'" type="button" class="soft-btn" :disabled="busy || running" @click="write(c, 'rewrite')">{{ T.rewrite }}</button>
            <button type="button" class="soft-btn" :disabled="busy || running" @click="removing = c">{{ T.remove }}</button>
          </article>

          <div class="plain-card__bar">
            <button type="button" class="soft-btn" :disabled="busy || running" @click="act('POST', '/chapters', {})">{{ T.addChapter }}</button>
            <button v-if="next" type="button" class="soft-btn" :disabled="busy || running" @click="writeItems([], true)">{{ T.writeAll }}</button>
          </div>
          <div v-if="steps.length" class="plain-card__bar">
            <input v-model="ask" class="field-input" type="text" maxlength="2000" :placeholder="T.ask" :aria-label="T.ask">
            <button type="button" class="soft-btn soft-btn--deep" :disabled="busy || running" @click="split">{{ chapters.length ? T.splitAgain : T.split }}</button>
          </div>
        </div>
      </PageFrame>
      <ConfirmDialog v-if="removing" :title="T.removeAsk" :message="T.removeText" warm :confirm-label="T.remove" :busy="busy" :error="actionError" @confirm="remove" @cancel="removing = null" />
    </div>`,
};
