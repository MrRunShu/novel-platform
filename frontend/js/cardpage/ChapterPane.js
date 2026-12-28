import { computed, nextTick, reactive, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { EditInPlace, Glyph, StateBlock, useDraft, useTask } from "../ui/index.js";
import { landOn } from "../ui/land.js";
import ChapterBrief from "./ChapterBrief.js";
import ChapterText from "./ChapterText.js";
import { CHAPTER, CHAPTERS } from "./labels.js";
import { changedParagraphs, countWords, paragraphs, pointsOf, revisionsOn } from "./model.js";
import WritingProcess from "./WritingProcess.js";

const AROUND = 2; // 顶行圆号：当前这章前后各列几章
const NEAR_END = 80; // 离最下面这么近，正文往下长时跟着滚

// 看某一章，就在下半块里，不跳页。顶行：回到清单、前后几章的圆号、编辑或停；下面是标题、这一章写什么、写章过程、正文。
// 会改到书的都走 perform（等结果）；换章、回清单各有事件。
export default {
  components: { ChapterBrief, ChapterText, EditInPlace, Glyph, StateBlock, WritingProcess },
  props: {
    chapter: { type: Object, required: true }, // route/stageStory.js 里的这一章
    chapters: { type: Array, required: true }, // 同上，这张卡的全部，按先后
    story: { type: String, default: "" }, // 这一章写什么那段话
    // 这一章单独取的：null = 还在读；{ chapterId, error } = 读失败；否则 { chapterId, text, process }。翻得快时晚到的是上一章的，chapterId 对不上就当成还在读
    detail: { type: Object, default: null },
    broken: { type: String, default: "" }, // 断了的原因
    items: { type: Array, default: () => [] }, // 这张卡的待处理：照意见改好的几段从这里认
    places: { type: Array, default: () => [] }, // AI 正在改的 [{ chapter_id, index, state }]
    para: { type: Object, default: null }, // 翻到第几段 { index, quiet }，见 CardPage 的 view
    busy: Boolean, // AI 正在这张卡上干活
    perform: { type: Function, required: true },
  },
  emits: ["back", "open", "retry"],
  setup(props) {
    const body = ref(null);
    const titleBox = ref(null);
    const own = computed(() => (props.detail?.chapterId === props.chapter.id ? props.detail : null));
    const at = computed(() => props.chapters.findIndex((c) => c.id === props.chapter.id));
    const nearby = computed(() => {
      const from = Math.max(0, Math.min(at.value - AROUND, props.chapters.length - AROUND * 2 - 1));
      return props.chapters.slice(from, from + AROUND * 2 + 1);
    });
    const phase = computed(() => own.value?.process?.phase || "");
    const live = computed(() => props.chapter.state === "writing" || !!phase.value);
    const broke = computed(() => !live.value && props.chapter.state === "broken");
    const unwritten = computed(() => !live.value && props.chapter.state === "empty");
    const paras = computed(() => paragraphs(own.value?.text));
    const words = computed(() => countWords(own.value?.text));
    const waiting = computed(() => new Map(props.places.filter((x) => x.chapter_id === props.chapter.id).map((x) => [x.index, x.state])));
    const revisions = computed(() => revisionsOn(paras.value, props.items, props.chapter.id));
    const points = computed(() => pointsOf(props.chapter));

    const act = (type, more = {}) => props.perform({ type, chapterId: props.chapter.id, ...more });
    const task = reactive(useTask()); // 停、接着写、重写、删：一次一件
    const press = (type) => task.run(() => act(type), type);

    // ---- 整章一起改字 ----
    const { draft, open, save, drop } = useDraft(() => `chapter:${props.chapter.id}/text`, () => paras.value);
    const store = () => save((now) => {
      const edits = changedParagraphs(JSON.parse(draft.value.from), now);
      return edits.length ? act("edit-text", { edits }) : true;
    });

    // 点名要看的那一段：等正文出来了翻过去，亮一下
    const inSight = (el) => {
      const [at, box] = [el, body.value].map((x) => x.getBoundingClientRect());
      return at.top >= box.top && at.top < box.bottom;
    };
    watch(() => [props.para, paras.value.length > 0], async ([to, ready], before) => {
      if (!to || !ready || (before && to === before[0] && before[1])) return;
      await nextTick();
      await nextTick(); // 换了章的，等它先回到最上面
      if (to.quiet && [...body.value.querySelectorAll("[data-fix]")].some(inSight)) return;
      const el = body.value?.querySelector(`[data-para="${to.index}"]`);
      el?.scrollIntoView({ block: "center" });
      landOn(el);
    }, { immediate: true });
    // 换一章从头看；正在写的跟着往下滚，他往上翻了就不拉他
    watch(() => props.chapter.id, () => (task.clear(), nextTick(() => body.value && (body.value.scrollTop = 0))));
    watch(() => own.value?.text?.length, async () => {
      const box = body.value;
      if (!live.value || !box || box.scrollHeight - box.scrollTop - box.clientHeight > NEAR_END) return;
      await nextTick();
      box.scrollTop = box.scrollHeight;
    });
    return { body, titleBox, own, at, nearby, live, phase, broke, unwritten, paras, words, waiting, revisions, points, act, task, press, draft, open, store, drop, COMMON, CHAPTER, CHAPTERS };
  },
  template: `
    <section class="cp-read" data-land :aria-label="COMMON.chapter(chapter.no)">
      <header class="cp-read__top">
        <button type="button" class="cp-tb cp-tb--go" :title="CHAPTER.backTip" @click="$emit('back')">{{ CHAPTER.back }}</button>
        <button type="button" class="cp-ib" :disabled="at <= 0" :aria-label="CHAPTER.prev" :title="CHAPTER.prev" @click="$emit('open', chapters[at - 1].id)"><Glyph name="left" /></button>
        <button v-for="c in nearby" :key="c.id" type="button" class="cp-num" :class="['cp-num--' + c.state, { 'cp-num--on': c.id === chapter.id }]" :aria-current="c.id === chapter.id ? 'true' : null"
                :aria-label="COMMON.chapter(c.no)" :title="COMMON.chapter(c.no) + (c.title ? '「' + c.title + '」' : '')" @click="c.id !== chapter.id && $emit('open', c.id)">{{ c.no }}</button>
        <button type="button" class="cp-ib" :disabled="at >= chapters.length - 1" :aria-label="CHAPTER.next" :title="CHAPTER.next" @click="$emit('open', chapters[at + 1].id)"><Glyph name="right" /></button>
        <span class="ui-sp"></span>
        <span v-if="task.error || (draft && draft.error)" class="fm-warn ui-one" role="alert" :title="task.error || draft.error">{{ task.error || draft.error }}</span>
        <button v-if="live" type="button" class="cp-sb" :disabled="!!task.busy" @click="press('stop')">{{ COMMON.stop }}</button>
        <template v-else-if="draft"><span class="cp-sub cp-read__hint">{{ CHAPTER.editing }}</span>
          <button type="button" class="cp-tb cp-read__del" :disabled="draft.busy || !!task.busy" @click="press('remove-chapter')">{{ CHAPTER.remove }}</button>
          <button type="button" class="cp-sb" :disabled="draft.busy" @click="drop">{{ COMMON.cancel }}</button><button type="button" class="cp-pb" :disabled="draft.busy" @click="store">{{ draft.busy ? COMMON.saving : COMMON.save }}</button></template>
        <template v-else-if="chapter.state === 'done' && paras.length"><span class="cp-sub cp-read__hint">{{ CHAPTER.hint }}</span>
          <button type="button" class="cp-tb cp-tb--line" :disabled="busy" @click="open">{{ CHAPTER.edit }}</button></template>
      </header>
      <div ref="body" class="cp-read__body" data-scroll="text"><div class="cp-read__in">
        <div class="cp-read__title"><span class="cp-sub">{{ COMMON.chapter(chapter.no) }}</span>
          <EditInPlace ref="titleBox" class="cp-read__rename" :keep="'chapter:' + chapter.id + '/title'" :value="chapter.named ? chapter.title : ''" :label="CHAPTER.name" :placeholder="COMMON.unnamed" :save="(value) => act('edit-chapter', { field: 'title', value })" :max="40" buttons work><template #view><h2 class="ui-serif">{{ chapter.named ? chapter.title : live ? CHAPTER.naming : COMMON.unnamed }}</h2></template></EditInPlace>
          <em v-if="chapter.turning" class="cp-tag cp-tag--turn">{{ CHAPTERS.turn }}</em>
          <em v-if="live" class="cp-tag cp-tag--ai">{{ CHAPTERS.writing }}</em><em v-else-if="broke" class="cp-tag cp-tag--broke">{{ CHAPTERS.broken }}</em><span v-else-if="words" class="cp-sub">{{ CHAPTER.words(words) }}</span>
          <button v-if="!live" type="button" class="cp-ib cp-read__pen" :aria-label="COMMON.rename" :title="COMMON.rename" @click="titleBox.edit()"><Glyph name="edit" /></button></div>
        <ChapterBrief :chapter-id="chapter.id" :story="story" :points="points" :live="live" :locked="busy" :written="!unwritten"
                      :save="(value) => act('edit-chapter', { field: 'story', value })" :rewrite="(story) => act('rewrite-chapter', { story })" />
        <StateBlock v-if="!own" kind="loading" />
        <StateBlock v-else-if="own.error" kind="error" :text="own.error" @retry="$emit('retry')" />
        <template v-else>
          <WritingProcess v-if="own.process" :key="chapter.id" :process="own.process" />
          <p v-if="live && !paras.length" class="cp-read__wait">{{ CHAPTER.waiting }}</p>
          <div v-else-if="unwritten" class="cp-read__none"><span>{{ CHAPTER.unwritten }}</span><button type="button" class="cp-pb" :disabled="busy || !!task.busy" @click="press('write-chapter')">{{ CHAPTER.write }}</button></div>
          <ChapterText v-if="paras.length" :chapter-id="chapter.id" :paras="paras" :writing="live && phase !== 'checking' && phase !== 'revising'" :fixed="live || broke || busy" :editing="draft && !live ? draft.now : null" :waiting="waiting" :revisions="revisions"
                       :send="(index, text) => act('opinion', { index, before: paras[index], text })" />
          <div v-if="broke" class="cp-broke" role="status"><b>{{ CHAPTER.broke }}</b><span>{{ broken }}{{ CHAPTER.kept(words) }}</span>
            <button type="button" class="cp-pb" :disabled="busy || !!task.busy" @click="press('resume-chapter')">{{ CHAPTER.resume }}</button><button type="button" class="cp-sb" :disabled="busy || !!task.busy" @click="press('rewrite-chapter')">{{ CHAPTER.rewrite }}</button></div>
        </template>
      </div></div>
    </section>`,
};
