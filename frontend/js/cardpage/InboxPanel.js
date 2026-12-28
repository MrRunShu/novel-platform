import { computed, ref, watch } from "vue";
import { COMMON, circled } from "../labels/base.js";
import { countInbox } from "../book/inbox.js";
import { REVIEW } from "../review/labels.js";
import { failureOf } from "../review/model.js";
import { StateBlock, useTask } from "../ui/index.js";
import InboxRow from "./InboxRow.js";
import ReviewBatch from "./ReviewBatch.js";
import { INBOX } from "./labels.js";
import { inboxRows } from "./model.js";
import { ALL, firstStage, placeItems, settledOf, stageRows, viewOf } from "./reviewModel.js";

// 「审核」页签：左边一列阶段（几件等他定、正在审），右边是这一段的意见，一次审核一组，另有审过的记录。
// 放的是等他定的那些事（要选的、查出的问题、等点头的、报错）和建议（排最后，不算进件数）。
// 和聊天里等处理的卡是同一份数据、同一种回答，这边定了那边跟着收。
export default {
  components: { InboxRow, ReviewBatch, StateBlock },
  props: {
    items: { type: Array, required: true },
    count: { type: Number, required: true }, // 等他定几件，页头、页签上是同一个数
    reviews: { type: Object, default: null }, // { data: GET /cards/{卡}/reviews 的回复，还没读出来是 null, error, slot 审核那个位上最近的一件活 }
    route: { type: Object, required: true },
    stages: { type: Array, required: true }, // 路线图上的阶段 [{ id, no, name }]
    revising: { type: Array, default: () => [] }, // AI 正在照意见改哪几段
    view: { type: Object, required: true }, // 用到 stage（"" 是没点过，自己挑一个）、review（点名要看哪一次）、filter，见 CardPage 的 emptyView
    perform: { type: Function, required: true },
  },
  emits: ["update:view", "go", "discuss", "retry"],
  setup(props, { emit }) {
    const { busy, error, run } = useTask();
    const reviews = computed(() => props.reviews?.data || []);
    const slot = computed(() => props.reviews?.slot || null);
    const unread = computed(() => (!props.reviews?.data && props.reviews?.error) || "");
    const ready = computed(() => !!props.reviews?.data || !!unread.value);
    const placed = computed(() => placeItems(props.items, { reviews: reviews.value, route: props.route, slot: slot.value }));
    const stages = computed(() => stageRows(props.stages, placed.value, reviews.value));

    // 挑好了就停在那里：处理完一件、后台又审起来，都不能把他正看着的这一段换掉
    const picked = ref("");
    const known = (id) => id === ALL || props.stages.some((s) => s.id === id);
    const first = () => firstStage(props.stages, placed.value, reviews.value, props.view.review);
    watch([ready, () => props.view.stage, () => props.view.review, () => props.stages.length], () => {
      if (known(props.view.stage)) picked.value = props.view.stage;
      else if (ready.value) picked.value = first();
    }, { immediate: true });
    const now = computed(() => (known(picked.value) ? picked.value : ALL));
    const pick = (id) => emit("update:view", { stage: id, review: "", filter: "all" });

    const shown = computed(() => viewOf(now.value, placed.value, reviews.value));
    const stage = computed(() => stages.value.find((s) => s.id === now.value) || null);
    const kindsOf = (kind) => shown.value.items.filter((x) => x.kind === kind).length;
    const tabs = computed(() => [{ key: "all", text: COMMON.all, n: countInbox(shown.value.items) }, ...Object.entries(INBOX.kind).map(([key, text]) => ({ key, text, n: kindsOf(key) }))].filter((t) => t.key === "all" || t.n));
    const filter = computed(() => (tabs.value.some((t) => t.key === props.view.filter) ? props.view.filter : "all")); // 这一类处理完了，自己回到全部
    const rowsOf = (items) => inboxRows(items).filter((r) => filter.value === "all" || r.kind === filter.value);
    const waiting = computed(() => new Set(props.items.map((x) => x.id)));
    const batches = computed(() => shown.value.batches.map(({ review, items }) => ({ review, items, rows: rowsOf(items), settled: settledOf(review, waiting.value, props.revising), stage: now.value === ALL ? props.stages.find((s) => s.id === review.stage_id) : null })));
    const homeless = computed(() => countInbox(viewOf(ALL, placed.value, []).homeless));
    const failure = (id) => failureOf(id, slot.value);

    const running = computed(() => reviews.value.some((r) => r.state === "running") || slot.value?.state === "running"); // 改一条意见、合成一章也占着审核的位
    const canReview = computed(() => props.route.chapters.some((c) => c.status === "done"));
    const nowTip = computed(() => (running.value ? REVIEW.isRunning : canReview.value ? REVIEW.nowTip : REVIEW.noChapters));
    async function reviewNow() {
      if (await run(() => props.perform({ type: "review-now" }))) emit("update:view", { stage: "", review: reviews.value.at(-1)?.id || "", filter: "all" });
    }
    return { ALL, busy, error, list: reviews, unread, ready, stages, now, pick, shown, stage, tabs, filter, rowsOf, batches, homeless, countInbox, failure, running, canReview, nowTip, reviewNow, circled, COMMON, INBOX, REVIEW };
  },
  template: `
    <StateBlock v-if="!ready && !items.length" kind="loading" class="cp-pf__state" />
    <div v-else-if="ready && !unread && !items.length && !list.length" class="cp-empty" data-land="inbox"><i class="cp-empty__mark" aria-hidden="true">✓</i><b>{{ REVIEW.never }}</b><span>{{ REVIEW.neverText }}</span>
      <button v-if="canReview" type="button" class="cp-sb" :disabled="busy" :title="nowTip" @click="reviewNow">{{ REVIEW.now }}</button>
      <p v-if="error" class="cp-it__error" role="alert">{{ error }}</p></div>
    <div v-else class="rv" data-land="inbox">
      <nav class="rv-side" :aria-label="REVIEW.stages">
        <div class="rv-side__list" data-scroll>
          <button type="button" class="rv-stage rv-stage--all" :aria-current="now === ALL" @click="pick(ALL)"><span class="rv-stage__text"><b>{{ REVIEW.allStages }}</b><small>{{ REVIEW.times(list.length, homeless) }}</small></span><span v-if="count" class="cp-badge">{{ count }}</span></button>
          <button v-for="s in stages" :key="s.id" type="button" class="rv-stage" :class="{ 'rv-stage--even': s.no % 2 === 0 }" :data-stage="s.id" :aria-current="now === s.id" :title="s.name || INBOX.unnamed" @click="pick(s.id)">
            <span class="rv-stage__no" aria-hidden="true">{{ s.no }}</span>
            <span class="rv-stage__text"><b class="ui-serif ui-one">{{ s.name || INBOX.unnamed }}</b><small class="ui-one"><template v-if="s.running"><i class="rv-live" aria-hidden="true"></i>{{ REVIEW.running }}</template><template v-else-if="s.times">{{ REVIEW.passed(s.times, s.tips) }}</template><template v-else>{{ REVIEW.notYet }}</template></small></span>
            <span v-if="s.todo" class="cp-badge">{{ s.todo }}</span><span v-else-if="s.times && !s.running" class="rv-ok" :title="REVIEW.settled">✓</span></button>
        </div>
        <div class="rv-side__foot"><button type="button" class="cp-sb" :disabled="busy || running || !canReview" :title="nowTip" @click="reviewNow">{{ REVIEW.now }}</button>
          <p v-if="error" class="cp-it__error" role="alert">{{ error }}</p></div>
      </nav>
      <div class="cp-inbox" :key="now" data-scroll="list">
        <div class="cp-inbox__head">
          <b class="rv-name" :title="stage?.name || null"><span v-if="stage" class="rv-stage__no" aria-hidden="true">{{ stage.no }}</span><span class="ui-one" :class="stage && 'ui-serif'">{{ stage ? stage.name || INBOX.unnamed : REVIEW.allStages }}</span></b>
          <span v-if="shown.items.length" class="cp-inbox__tabs" role="radiogroup" :aria-label="INBOX.filterLabel"><button v-for="t in tabs" :key="t.key" type="button" class="cp-chip" role="radio" :aria-checked="t.key === filter" @click="$emit('update:view', { filter: t.key })">{{ t.text }} {{ t.n }}</button></span>
          <span class="ui-sp"></span><span v-if="tabs.some((t) => t.key === 'tip')" class="cp-sub">{{ INBOX.tipsNote }}</span></div>
        <div v-if="unread" class="rv-batch__line cp-it__error" role="alert">{{ unread }} <button type="button" class="cp-lk" @click="$emit('retry')">{{ COMMON.retry }}</button></div>
        <template v-if="rowsOf(shown.homeless).length"><p class="rv-group">{{ REVIEW.homeless(countInbox(shown.homeless) || shown.homeless.length) }}</p>
          <InboxRow v-for="r in rowsOf(shown.homeless)" :key="r.id" :row="r" :perform="perform" :failure="failure(r.id)" @go="$emit('go', $event)" @discuss="$emit('discuss', $event)" /></template>
        <InboxRow v-for="r in rowsOf(shown.loose)" :key="r.id" :row="r" :perform="perform" :failure="failure(r.id)" @go="$emit('go', $event)" @discuss="$emit('discuss', $event)" />
        <div v-if="!shown.items.length && !batches.length" class="cp-empty cp-empty--s"><b>{{ stage ? REVIEW.stageNever : REVIEW.never }}</b><span>{{ stage ? REVIEW.stageNeverText : REVIEW.neverText }}</span></div>
        <div v-else-if="!shown.items.length && !batches.some((b) => b.review.state === 'running')" class="cp-empty cp-empty--s"><i class="cp-empty__mark" aria-hidden="true">✓</i><b>{{ stage ? REVIEW.stageClear : REVIEW.clear }}</b><span>{{ REVIEW.clearText }}</span></div>
        <ReviewBatch v-for="b in batches" :key="b.review.id" :review="b.review" :items="b.items" :settled="b.settled" :stage="b.stage ? circled(b.stage.no) + ' ' + (b.stage.name || INBOX.unnamed) : ''" :wanted="view.review === b.review.id" :only="filter !== 'all'" :perform="perform" @go="$emit('go', $event)">
          <InboxRow v-for="r in b.rows" :key="r.id" :row="r" :perform="perform" :failure="failure(r.id)" @go="$emit('go', $event)" @discuss="$emit('discuss', $event)" />
        </ReviewBatch>
        <template v-if="shown.whole.length && filter === 'all'"><p class="rv-group">{{ REVIEW.whole(shown.whole.length) }}<span class="cp-sub">{{ REVIEW.wholeHint }}</span></p>
          <InboxRow v-for="r in rowsOf(shown.whole)" :key="r.id" :row="r" :perform="perform" :failure="failure(r.id)" @go="$emit('go', $event)" @discuss="$emit('discuss', $event)" /></template>
      </div>
    </div>`,
};
