import { computed, nextTick, onErrorCaptured, ref, watch } from "vue";
import { skillsUsed } from "../book/chatRows.js";
import { COMMON, jobText } from "../labels/base.js";
import { SkillsUsed, StateBlock } from "../ui/index.js";
import { PANEL, ROW } from "./labels.js";
import { usePanel } from "./panelContext.js";
import { DoneRow, ErrorRow, HintRow, PointerRow } from "./recordRows.js";
import ReportCard from "./ReportCard.js";
import ReviewCard from "../review/ReviewCard.js";
import { AiRow, AuthorRow, NoticeRow } from "./speechRows.js";
import { useStickToBottom } from "./useStickToBottom.js";

const KINDS = { author: AuthorRow, notice: NoticeRow, ai: AiRow, hint: HintRow, done: DoneRow, pointer: PointerRow, change: DoneRow, report: ReportCard, review: ReviewCard, error: ErrorRow };
const FOUND_MS = 2500; // 搜索点过来的那一句亮这么久

// 记录里的一行。外层这个 div 带 content-visibility：几百行的长对话只排看得见的那些。
// 一行画不出来（不认识的种类、内容缺了一块）只写一句「无法显示」，别的行照常
const LogRow = {
  components: { SkillsUsed },
  props: { row: { type: Object, required: true }, latest: Boolean, working: Boolean, found: Boolean, skills: { type: Array, default: () => [] } },
  setup(props) {
    const view = KINDS[props.row.kind];
    const broken = ref(!view);
    onErrorCaptured((e) => {
      console.warn("这条消息画不出来", props.row.id, e);
      broken.value = true;
      return false;
    });
    const extra = () => (props.row.kind === "report" ? { latest: props.latest, working: props.working } : {});
    return { view, broken, extra, fresh: usePanel().arriving.value, ROW };
  },
  template: `
    <div class="ch-row" :class="{ 'ch-row--fresh': fresh, 'ch-row--found': found }" :data-row="row.id" :data-kind="row.kind">
      <div v-if="broken" class="ch-hint">{{ ROW.broken }}</div><component :is="view" v-else :row="row" v-bind="extra()" /><SkillsUsed :names="skills" /></div>`,
};

// 来往记录：自己滚，新的在最下面；作者往上翻时不动，右下出「回到最新」。
export default {
  components: { LogRow, StateBlock },
  props: {
    conversation: { type: Object, required: true }, // {id, state, error, rows}
    reply: { type: Object, default: null },
    job: { type: Object, default: null },
    broken: Boolean, // 有一件活断在半路，等作者点「继续」
    target: { type: String, default: "" }, // 要停在哪一行；那一行还没读出来就等它
  },
  emits: ["stop-job", "reload", "reached"],
  setup(props, { emit }) {
    const box = ref(null);
    const content = ref(null);
    const { arriving } = usePanel();
    const { stuck, toEnd, release, onScroll, onHand, onGrab } = useStickToBottom(box, content);
    const rows = computed(() => props.conversation.rows.filter((r) => r.kind !== "skills"));
    const used = computed(() => skillsUsed(props.conversation.rows, !!props.reply));
    const latestReport = computed(() => rows.value.findLast((r) => r.kind === "report")?.id);
    const working = computed(() => !!props.job || props.broken);
    // 第一个字出来以后，那一行自己就在长，不再另写「正在想」
    const waiting = computed(() => !!props.reply && !rows.value.at(-1)?.streaming);

    const found = ref("");
    let foundTimer = null;
    watch([() => props.target, () => props.conversation.id, () => props.conversation.state, () => rows.value.length], async ([target]) => {
      const row = target && box.value?.querySelector(`[data-row="${CSS.escape(target)}"]`);
      if (!row) return;
      release();
      row.scrollIntoView({ block: "center" });
      // 没画过的行高度是估的：画出来以后再对一次
      await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      row.scrollIntoView({ block: "center" });
      found.value = target;
      clearTimeout(foundTimer);
      foundTimer = setTimeout(() => (found.value = ""), FOUND_MS);
      emit("reached");
    }, { immediate: true, flush: "post" });
    // 换了对话停在最新处；一次读出来的历史不算「新来的」
    watch([() => props.conversation.id, () => props.conversation.state], async () => {
      arriving.value = false;
      await nextTick();
      if (!props.target) toEnd();
      arriving.value = true;
    }, { immediate: true });
    // 自己刚说了话：不管原来翻到哪，都回到最新
    watch(() => rows.value.findLast((r) => r.kind === "author")?.id, () => !props.target && nextTick(toEnd));
    // 作者点开、收起记录里的一段时，别跟着拉到底
    const onClick = (e) => e.target.closest("[aria-expanded]") && release();
    return { box, content, stuck, toEnd, onScroll, onHand, onGrab, onClick, rows, used, latestReport, working, waiting, found, PANEL, ROW, jobText, COMMON };
  },
  template: `
    <div class="ch-logwrap">
      <div ref="box" class="ch-box" role="log" :aria-label="PANEL.log" tabindex="0" data-scroll @scroll.passive="onScroll" @wheel.passive="onHand" @touchmove.passive="onHand" @keydown="onHand" @pointerdown="onGrab">
        <div ref="content" class="ch-log" :class="{ 'ch-log--empty': !rows.length && !job && !reply }" @click.capture="onClick">
          <StateBlock v-if="conversation.state === 'loading'" kind="loading" />
          <StateBlock v-else-if="conversation.state === 'error'" kind="error" :text="conversation.error" @retry="$emit('reload')" />
          <template v-else>
            <p v-if="!rows.length && !job && !reply" class="ch-empty">{{ PANEL.empty }}</p>
            <LogRow v-for="r in rows" :key="r.id" :row="r" :latest="r.id === latestReport" :working="working && r.id === latestReport" :found="r.id === found" :skills="used.get(r.id)" />
            <div v-if="job" class="ch-row"><div class="ch-pg" role="status">
              <i class="ch-gold" aria-hidden="true"></i><span class="ch-pg__text">{{ jobText(job) }}</span>
              <button type="button" class="ch-stop" :disabled="job.stopping" :title="job.kind === 'push' ? ROW.stopTip.push : ROW.stopTip.other" @click="$emit('stop-job')">
                <i aria-hidden="true"></i>{{ job.stopping ? ROW.stopping : COMMON.stop }}</button></div></div>
            <div v-if="waiting" class="ch-row"><div class="ch-dots" role="status">{{ reply.stopping ? ROW.stopping : reply.text || ROW.thinking }}<i></i><i></i><i></i></div></div>
          </template>
        </div>
      </div>
      <button v-if="!stuck" type="button" class="ch-toend" @click="toEnd">{{ PANEL.toEnd }} ↓</button>
    </div>`,
};
