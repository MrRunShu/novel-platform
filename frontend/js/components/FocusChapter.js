import { computed, ref } from "vue";
import { api, errorText } from "../api.js";
import { CHAPTER_STATUS, TONE_TAG, chapterHeading, oversteps, toneOf, verdictOf } from "../chapterInfo.js";
import { formatNumber, snippet, wordCount } from "../format.js";
import { LABELS, LINES } from "../labels.js";
import { AnnoEntry, AnnoPop } from "./Annotation.js";
import EditableText from "./EditableText.js";
import ChapterLines from "./lines/ChapterLines.js";
import { isOpen } from "../annotations.js";

// 聚焦页里的一章（画布的 pl-row）：左边是章节点和往下连的竖线，右边是章卡 + 章末 + 写完后的"实际"。
// 章卡：标题（写过的点了进章页）、状态标签、字数、转折点徽标、"✦ AI 刚改"、"写这一章"；本章任务；"展开这一章的细节"
// （这一章看得到 / 看不到（没发给它）/ 看看写章组件）。
// 章末：普通章是这一章自己的章末情形；最后一章显示并改的是卡的终点（终点只存卡上一处，最后一章自己的章末不再单独显示）。
// 写完的章并排一条"实际"（摘要，可改）和 ✓ 达成 / ⚠ 偏离加那一句话。写完的章任务、章末只读；正在写章（disabled）时什么都不能改。
// 批注（和直接改是两条路）：本章任务、章末（最后一章是终点）、写完后的"实际"各有一个"批注"入口；写完的章任务、章末没有入口。
// 改动交给上层（savePlan、saveEndpoint 返回 Promise），这里不碰接口，只有"看看写章组件"自己取。
const L = LABELS.focus;

export default {
  components: { AnnoEntry, AnnoPop, ChapterLines, EditableText },
  props: {
    chapter: { type: Object, required: true }, // GET chapters 的一项
    base: { type: String, required: true }, // 这张卡的接口路径，取写章组件用
    to: { type: String, required: true }, // 章页的路由
    disabled: Boolean,
    canWrite: Boolean, // 这是下一个要写的待写章：标题行右边有"写这一章"
    isLast: Boolean, // 这是这张卡的最后一章：章末就是卡的终点，竖线到此为止
    endpoint: { type: String, default: "" },
    pending: Boolean, // 这张卡还是 AI 新建、没被认可的：待写章用淡桂花样式
    turnings: { type: Array, default: () => [] }, // 挂在这一章上的转折点（plot）
    highlight: Boolean, // 从卡页点进来定位到这一章：短暂高亮
    delay: { type: Number, default: 0 }, // 淡桂花章依次浮现的间隔（秒）
    scope: { type: String, required: true }, // 批注说明条属于哪个对话
    savePlan: { type: Function, required: true }, // (fields) => Promise
    saveEndpoint: { type: Function, required: true }, // (text) => Promise
  },
  emits: ["write", "delete"],
  setup(props) {
    const written = computed(() => props.chapter.status !== CHAPTER_STATUS.PLANNED);
    const done = computed(() => props.chapter.status === CHAPTER_STATUS.DONE);
    const mode = computed(() => (written.value ? "solid" : props.pending ? "pend" : "plan"));
    const heading = computed(() => chapterHeading(props.chapter.position, props.chapter.title));
    const tag = computed(() => TONE_TAG[toneOf(props.chapter)]);
    const words = computed(() => `${formatNumber(wordCount(props.chapter.body))} 字`);
    const verdict = computed(() => verdictOf(props.chapter.check));
    const over = computed(() => oversteps(props.chapter.check));
    const badges = computed(() =>
      props.turnings.map((t) => ({
        id: t.id,
        setup: !!t.tag,
        text: [`⚑ ${L.turning}`, written.value && L.happened, t.tag && L.setup].filter(Boolean).join(" · ") + (t.content ? `：${snippet(t.content, 24)}` : ""),
        title: t.content,
      })),
    );

    const pack = ref(null); // {sections, source}
    const packError = ref("");
    const packBusy = ref(false);
    async function loadPack(event) {
      if (!event.target.open || pack.value || packBusy.value) return;
      packBusy.value = true;
      packError.value = "";
      try {
        pack.value = await api("GET", `${props.base}/chapters/${encodeURIComponent(props.chapter.id)}/bundle`);
      } catch (e) {
        packError.value = errorText(e);
      } finally {
        packBusy.value = false;
      }
    }
    // 每处批注的描述：id 按章 id 定，章换了位置也还是同一处；章末对最后一章是卡的终点
    const A = LABELS.anno.where;
    const anno = (part, kind, label) => ({ noteId: `${props.chapter.id}:${part}`, label, target: { kind, chapter_id: props.chapter.id }, scope: props.scope });
    const annoTask = computed(() => anno("task", "chapter_task", A.task(props.chapter.position)));
    const annoEnd = computed(() => anno("end", "chapter_end", A.end(props.chapter.position, props.isLast)));
    const annoActual = computed(() => anno("actual", "chapter_actual", A.actual(props.chapter.position)));
    // 最后一章的"终点"是卡的终点，写完了也能批注；其余章写完后任务、章末只读，没有入口
    const endNotable = computed(() => props.isLast || !done.value);
    const field = (name) => (text) => props.savePlan({ [name]: text });
    return { L, LN: LINES.chapterLines, isOpen, annoTask, annoEnd, annoActual, endNotable, written, done, mode, heading, tag, words, verdict, over, badges, pack, packError, packBusy, loadPack, field };
  },
  template: `
    <div class="pl-row" :id="'fchap-' + chapter.id" :class="{ 'pl-weave': mode === 'pend', 'pl-row--hit': highlight }" :style="{ '--d': delay + 's' }">
      <div class="pl-seg" :class="isLast ? 'none' : mode"></div>
      <div class="pl-node" :class="[mode, { tp: turnings.length }]" aria-hidden="true"><span>{{ chapter.position }}</span></div>

      <article class="pl-card" :class="{ ai: mode === 'pend', plan: mode === 'plan' }">
        <header class="pl-card-h">
          <router-link v-if="written" class="pl-ttl pl-ttl-link serif" :to="to" :aria-label="'打开' + heading" title="进入这一章">{{ heading }}</router-link>
          <h3 v-else class="pl-ttl serif">{{ heading }}</h3>
          <span class="pill-tag" :class="tag.kind && 'pill-tag--' + tag.kind">{{ tag.text }}</span>
          <span v-if="written" class="pl-words">{{ words }}</span>
          <span v-for="b in badges" :key="b.id" class="pl-tpb" :class="{ setup: b.setup }" :title="b.title">{{ b.text }}</span>
          <span v-if="chapter.ai_touched" class="pl-aitag">{{ L.aiTouched }}</span>
          <span class="pl-acts">
            <button v-if="canWrite" type="button" class="pl-act" :disabled="disabled || !chapter.task" @click="$emit('write')">{{ L.write }}</button>
            <button type="button" class="soft-btn soft-btn--warm" :disabled="disabled" :title="disabled ? '正在写章，写完再改' : ''" @click="$emit('delete')">{{ L.remove }}</button>
          </span>
        </header>

        <div class="fchap__row" :class="{ 'pl-sel': isOpen(annoTask.noteId) }">
          <span class="fchap__k">{{ L.task }}<AnnoEntry v-if="!done" :a="annoTask" :disabled="disabled" /></span>
          <EditableText :value="chapter.task" :label="L.task" placeholder="这一章要发生什么？点这里写" :readonly="disabled || done" :save="field('task')" />
        </div>
        <AnnoPop v-if="!done" :a="annoTask" />

        <details class="pl-more">
          <summary>{{ L.details }}</summary>
          <div class="pl-line"><span class="pl-lbl">{{ L.sees }}</span>
            <template v-if="chapter.needs.length"><span v-for="n in chapter.needs" :key="n.ref" class="pl-chip clear">{{ n.name }}</span></template>
            <span v-else class="fchap__none">没有点名的设定</span>
          </div>
          <div class="pl-line pl-fogrow"><span class="pl-lbl">{{ L.unseen }}</span>
            <template v-if="chapter.withheld.length"><span v-for="w in chapter.withheld" :key="w.name" class="pl-chip fog" aria-hidden="true">{{ w.name }}（{{ w.type }}）</span></template>
            <span v-else class="fchap__none">没有</span>
          </div>
          <div v-if="chapter.lines?.length" class="pl-line"><span class="pl-lbl">{{ LN.title }}</span><ChapterLines :lines="chapter.lines" detail /></div>
          <details class="pl-pack" @toggle="loadPack">
            <summary>{{ L.pack }}</summary>
            <p v-if="packBusy" class="fchap__none">加载中…</p>
            <p v-if="packError" class="form-error" role="alert">{{ packError }}</p>
            <div v-if="pack" class="pl-packbox">
              <span class="fchap__packnote">{{ pack.source === 'snapshot' ? L.packSent : L.packWillSend }}</span>
              <div v-for="s in pack.sections" :key="s.key" class="pl-p"><b>{{ s.title }}</b><span class="pl-p__text">{{ s.text }}</span></div>
            </div>
          </details>
        </details>
      </article>

      <div class="pl-ribbon" :class="{ end: isLast, 'pl-sel': isOpen(annoEnd.noteId) }">
        <span class="pl-rl">{{ isLast ? L.endpoint : done ? L.plannedEnd : L.end }}</span>
        <EditableText v-if="isLast" class="pl-rt" :value="endpoint" :label="L.endpoint" placeholder="这张卡最后停在哪里？点这里写" :readonly="disabled" :save="saveEndpoint" />
        <EditableText v-else class="pl-rt" :value="chapter.end_state" :label="L.end" placeholder="这一章写到哪里停？点这里写" :readonly="disabled || done" :save="field('end_state')" />
        <AnnoEntry v-if="endNotable" :a="annoEnd" :disabled="disabled" />
      </div>
      <AnnoPop v-if="endNotable" :a="annoEnd" />

      <div v-if="done" class="pl-actual" :class="{ 'pl-sel': isOpen(annoActual.noteId) }">
        <span class="pl-rl">{{ L.actual }}</span>
        <EditableText class="pl-rt" :value="chapter.summary" label="这一章的摘要" :max="150" placeholder="还没有摘要，点这里写" :readonly="disabled" :save="field('summary')" />
        <span v-if="verdict" class="pl-ck" :class="verdict.kind">{{ verdict.text }}</span>
        <span v-if="verdict?.note" class="pl-note-text">{{ verdict.note }}</span>
        <span v-if="over.length" class="pl-ck over">{{ L.overstep(over.join('、')) }}</span>
        <AnnoEntry :a="annoActual" :disabled="disabled" />
      </div>
      <AnnoPop v-if="done" :a="annoActual" />
    </div>`,
};
