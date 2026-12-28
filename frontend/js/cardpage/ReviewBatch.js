import { computed, ref, watch } from "vue";
import { Glyph, SkillsUsed, useTask } from "../ui/index.js";
import { REVIEW } from "../review/labels.js";
import { MOST_ROUNDS, doingOf, isUnfinished, roundOf, skippedIn, titleOf } from "../review/model.js";
import { isTip } from "../book/inbox.js";
import ReviewFix from "./ReviewFix.js";
import SettledRow from "./SettledRow.js";

// 一次审核：哪几章、为什么审、走到哪了；点开是还等他定的几条（插槽）、AI 改好的每一处、处理过的几条。
// 正在审的、还有事等他定的一上来就摊开；处理完最后一条也不突然合上，下次来才是收着的「审过」记录。
export default {
  components: { Glyph, ReviewFix, SettledRow, SkillsUsed },
  props: {
    review: { type: Object, required: true }, // GET /cards/{卡}/reviews 的一条
    items: { type: Array, required: true }, // 这一次里还等他定的
    settled: { type: Array, required: true }, // 处理过的，见 reviewModel.js 的 settledOf
    stage: { type: String, default: "" }, // 是哪个阶段的，看全部时才写
    wanted: Boolean, // 从别处点名要看这一次
    held: { type: String, default: "" }, // 这张卡上正在干什么：换回改前要等它
    only: Boolean, // 正按类别筛着：只看那几条
    perform: { type: Function, required: true },
  },
  emits: ["go"],
  setup(props) {
    const { busy, error, run } = useTask();
    const running = computed(() => props.review.state === "running");
    const open = ref(running.value || props.items.length > 0 || props.wanted);
    const showFixes = ref(running.value || props.wanted);
    const showOld = ref(false);
    watch([running, () => props.wanted], ([now, wanted]) => (now || wanted) && (open.value = showFixes.value = true));

    const todo = computed(() => props.items.filter((x) => !isTip(x)).length);
    const title = computed(() => titleOf(props.review));
    const doing = computed(() => doingOf(props.review));
    const round = computed(() => REVIEW.round(roundOf(props.review.id, props.review), MOST_ROUNDS));
    const stopped = computed(() => props.review.state === "stopped");
    const broke = computed(() => isUnfinished(props.review) && !stopped.value);
    const nothing = computed(() => !["fixes", "opinions", "ideas"].some((key) => props.review[key].length));
    const skipped = computed(() => skippedIn(props.review));
    const canGoOn = computed(() => stopped.value && !!props.review.job_id && props.review.chapters.length > 0); // 没有活的是他说过不要了
    // 停要等正在想的那一句回来才算完：这之前一直写着「正在停」
    const stopping = ref("");
    async function stop() {
      stopping.value = props.review.job_id;
      if (!(await run(() => props.perform({ type: "review-stop", jobId: props.review.job_id })))) stopping.value = "";
    }
    const goOn = () => run(() => props.perform({ type: "review-go-on", id: props.review.id }));
    const back = ({ chapter_id, round: nth, index }) => () => props.perform({ type: "review-back", id: props.review.id, where: { chapter_id, round: nth, index } });
    const restore = (id) => () => props.perform({ type: "review-restore", id: props.review.id, ideaId: id });
    return { stopped, nothing, skipped, restore, busy, error, running, open, showFixes, showOld, todo, title, doing, round, broke, canGoOn, stopping, stop, goOn, back, REVIEW };
  },
  template: `
    <section class="rv-batch" :data-review="review.id" :data-state="review.state">
      <div class="rv-batch__head" :class="{ 'rv-batch__head--live': running }">
        <button type="button" class="rv-batch__open" :aria-expanded="open" @click="open = !open"><Glyph name="down" class="rv-turn" :class="{ 'rv-turn--shut': !open }" /><b>{{ title }}</b><span class="cp-sub ui-one">{{ [stage, review.reason].filter(Boolean).join(' · ') }}</span></button>
        <span v-if="running" class="cp-tag cp-tag--ai">{{ round }}</span>
        <span v-else-if="broke || stopped" class="cp-tag cp-tag--broke">{{ REVIEW.broken }}</span>
        <span v-if="todo" class="cp-tag rv-tag--todo">{{ REVIEW.waiting(todo) }}</span>
        <span v-else-if="review.state === 'done' && !items.length" class="cp-sub">{{ REVIEW.allDone }}</span>
        <span class="ui-sp"></span>
        <span v-if="!running" class="cp-sub">{{ REVIEW.result(review.round, review.fixes.length) }}</span>
        <button v-if="running" type="button" class="cp-tb cp-tb--line" :disabled="busy || stopping === review.job_id" :title="REVIEW.stopTip" @click="stop">{{ stopping === review.job_id ? REVIEW.stopping : REVIEW.stop }}</button>
        <button v-if="canGoOn" type="button" class="cp-sb" :disabled="busy" @click="goOn">{{ REVIEW.goOn }}</button>
      </div>
      <p v-if="running" class="rv-doing rv-batch__line" role="status">{{ doing }}<i></i><i></i><i></i></p>
      <p v-else-if="stopped" class="rv-batch__line">{{ nothing ? REVIEW.stoppedEmpty : REVIEW.stopped }}</p>
      <p v-else-if="broke && review.error && !items.some((x) => x.kind === 'error')" class="rv-batch__line">{{ review.error }}</p>
      <p v-if="skipped" class="rv-batch__line">{{ skipped }}</p>
      <SkillsUsed class="rv-batch__line" :names="review.skills || []" />
      <p v-if="error" class="cp-it__error rv-batch__line" role="alert">{{ error }}</p>
      <template v-if="open">
        <slot />
        <p v-if="running && !items.length && !review.fixes.length" class="rv-batch__line">{{ REVIEW.soon }}</p>
        <template v-if="review.fixes.length && !only">
          <button type="button" class="rv-fold rv-fold--fix" :aria-expanded="showFixes" @click="showFixes = !showFixes"><Glyph name="down" class="rv-turn" :class="{ 'rv-turn--shut': !showFixes }" /><b>{{ REVIEW.fixes(review.fixes.length) }}</b><span class="cp-sub">{{ REVIEW.fixesHint }}</span></button>
          <template v-if="showFixes"><ReviewFix v-for="f in review.fixes" :key="f.chapter_id + f.round + '-' + f.index" :fix="f" :doing="held" :back="back(f)" @go="$emit('go', $event)" /></template>
        </template>
        <template v-if="settled.length && !only">
          <button type="button" class="rv-fold" :aria-expanded="showOld" @click="showOld = !showOld"><Glyph name="down" class="rv-turn" :class="{ 'rv-turn--shut': !showOld }" />{{ REVIEW.settledCount(settled.length) }}</button>
          <template v-if="showOld"><SettledRow v-for="x in settled" :key="x.id" :row="x" :restore="restore(x.id)" /></template>
        </template>
      </template>
    </section>`,
};
