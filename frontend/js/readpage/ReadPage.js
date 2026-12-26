import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { FormActs, Popover, StateBlock, refOf, useTask } from "../ui/index.js";
import ChangeNote from "./ChangeNote.js";
import ReadToc from "./ReadToc.js";
import { READ, cardName, chapterNo, gapNumber, gapText, pageTitle } from "./labels.js";
import { flattenToc, missingRanges, pageIndex, paragraphs } from "./pages.js";
import { useChapterText } from "./useChapterText.js";

const FONT = [16, 18, 21]; // 正文字号三档
const SIZE_MARK = [14, 17, 21]; // 三个「字」按钮自己的大小
const FOUND_MS = 2500;

// 正文页的主区：只用来读，一次一章。不含侧栏；夜间时外面的侧栏由页面自己加 ui-night。
// 读到哪（place）、字号（size：0｜1｜2）、夜间（night）都由外面存。place 指的章没了会回到开头，不改外面存的值，翻一页才改。
export default {
  components: { ChangeNote, FormActs, Popover, ReadToc, StateBlock },
  props: {
    bookName: { type: String, default: "" },
    toc: { type: Array, default: () => [] }, // 见 pages.js
    place: { type: String, default: "" },
    size: { type: Number, default: 1 },
    night: Boolean,
    loading: Boolean, // 目录还没到
    error: { type: String, default: "" }, // 目录读取失败
    loadChapter: { type: Function, required: true }, // (章的 id) => Promise<正文>
    exportBook: { type: Function, required: true }, // () => Promise：下载 txt
    loadPeople: { type: Function, required: true }, // (章的 id) => Promise<人和他有的项>，见 ChangeNote
    recordChange: { type: Function, required: true }, // (变化) => Promise<{ change_id }>
    undoChange: { type: Function, required: true }, // (change_id) => Promise
    rev: { type: Number, default: 0 }, // 书变过几次：变了就把正在看的这一章重取一遍
    quote: { type: String, default: "" }, // 要停在哪一句；停好了发 sought
  },
  emits: ["update:place", "update:size", "update:night", "go", "retry", "sought"], // go 带引用：chapter:id｜card:id 去故事卡页写它，person:id 看人物；一本空书是 page:overview
  setup(props, { emit }) {
    const main = ref(null);
    const scroller = ref(null);
    const article = ref(null);
    const tocOpen = ref(false);
    const exportOpen = ref(false);
    const exporting = reactive(useTask());

    const pages = computed(() => flattenToc(props.toc));
    const at = computed(() => pageIndex(pages.value, props.place));
    const page = computed(() => pages.value[at.value] || null);
    const prev = computed(() => pages.value[at.value - 1] || null);
    const next = computed(() => pages.value[at.value + 1] || null);
    const written = computed(() => pages.value.some((p) => p.kind === "chapter"));
    const chapterId = (p) => (p?.kind === "chapter" ? p.chapter.id : "");
    const { state: body, retry: reload, refresh } = useChapterText(props.loadChapter, () => ({ id: chapterId(page.value), nextId: chapterId(next.value) }));
    const paras = computed(() => paragraphs(body.text || ""));
    watch(() => props.rev, refresh);
    // 从变化记录、交代里点过来：停在那一句所在的一段，亮一下
    watch([() => props.quote, paras], async ([quote]) => {
      const hit = quote && paras.value.find((p) => p.text.includes(quote.trim()));
      if (!hit) return quote && paras.value.length && emit("sought"); // 原文后来改掉了
      await nextTick();
      await nextTick(); // 换章时先滚回开头，这里要在它后面
      const el = article.value?.querySelector(`[data-offset="${hit.offset}"]`);
      el?.scrollIntoView({ block: "center" });
      el?.classList.add("rp-p--found");
      setTimeout(() => el?.classList.remove("rp-p--found"), FOUND_MS);
      emit("sought");
    }, { immediate: true, flush: "post" });
    const missing = computed(() => missingRanges(pages.value));
    const unfinished = computed(() => pages.value.some((p) => p.kind === "gap"));
    // 换到另一张故事卡，或者只有卡里的章号时，标题前加卡名
    const turnTitle = (p) => (p.card.id !== page.value.card.id || (p.kind === "chapter" && p.chapter.no == null) ? cardName(p.card) + " · " : "") + pageTitle(p);

    const go = (p) => p && emit("update:place", p.key);
    // 去写：没写的一段还不知道是哪一章，去那张卡
    const target = () => (!page.value ? "page:overview" : chapterId(page.value) ? refOf("chapter", chapterId(page.value)) : refOf("card", page.value.card.id));
    // 失败了小窗要开着，原因写在里面
    const doExport = async () => (exportOpen.value = !(await exporting.run(props.exportBook)));
    const askExport = () => {
      exporting.clear();
      if (unfinished.value) exportOpen.value = !exportOpen.value;
      else doExport();
    };
    // 在输入框里、按着组合键、开着对话框时，← → 不翻页
    const onKey = (e) => {
      if (e.isComposing || e.defaultPrevented || e.ctrlKey || e.altKey || e.metaKey || e.shiftKey) return;
      if (e.target.closest?.("input, textarea, select, [contenteditable], dialog, [role=dialog], [role=radiogroup]")) return;
      if (e.key === "ArrowLeft") go(prev.value);
      if (e.key === "ArrowRight") go(next.value);
    };
    onMounted(() => document.addEventListener("keydown", onKey));
    onBeforeUnmount(() => document.removeEventListener("keydown", onKey));
    watch(() => page.value?.key, () => nextTick(() => scroller.value && (scroller.value.scrollTop = 0)));
    return { main, scroller, article, tocOpen, exportOpen, exporting, pages, at, page, prev, next, written, body, reload, paras, missing, unfinished, turnTitle, go, target, doExport, askExport,
      cardName, chapterNo, gapNumber, gapText, pageTitle, FONT, SIZE_MARK, COMMON, READ };
  },
  template: `
    <main ref="main" class="rp" :class="{ 'ui-night': night }">
      <header class="rp-top">
        <button type="button" class="rp-tool" :class="{ 'rp-tool--on': tocOpen }" :aria-expanded="tocOpen" :disabled="!pages.length" @click="tocOpen = !tocOpen">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 4h11M2.5 8h7M2.5 12h9" /></svg>{{ READ.toc }}</button>
        <span class="rp-run"><span class="ui-one">{{ bookName || COMMON.unnamed }}<template v-if="page">　·　{{ cardName(page.card) }}</template></span></span>
        <span class="ui-sp"></span>
        <span class="rp-sizes" role="group" :aria-label="READ.sizes">
          <button v-for="(px, i) in SIZE_MARK" :key="i" type="button" class="rp-size" :class="{ 'rp-size--on': size === i }" :style="{ fontSize: px + 'px' }" :aria-pressed="size === i"
                  :aria-label="READ.size[i]" :title="READ.size[i]" @click="$emit('update:size', i)">{{ READ.sizeMark }}</button></span>
        <button type="button" class="rp-tool" :class="{ 'rp-tool--on': night }" :aria-pressed="night" @click="$emit('update:night', !night)">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M13 9.8A5.5 5.5 0 0 1 6.2 3a5.5 5.5 0 1 0 6.8 6.8z" /></svg>{{ READ.night }}</button>
        <button type="button" class="rp-tool" :disabled="page?.kind !== 'chapter'" @click="$emit('go', target())">
          <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 13l.6-2.9L11 2.7l2.3 2.3-7.4 7.4L3 13zM9.7 4l2.3 2.3" /></svg>{{ READ.edit }}</button>
        <Popover :open="exportOpen" :width="340" align-right :label="READ.export" @close="exportOpen = false">
          <template #trigger><button type="button" class="rp-tool" :class="{ 'rp-tool--on': exportOpen }" :disabled="!written || exporting.busy" @click="askExport">
            <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.5v8M4.8 7.5 8 10.7l3.200-3.200M3 13.500h10" /></svg>{{ exporting.busy ? READ.exporting : READ.export }}</button></template>
          <div class="rp-export"><b>{{ READ.export }}</b>
            <span v-if="unfinished">{{ missing.length && missing.length <= 6 ? READ.exportMissing(missing) : READ.exportOpen }}</span>
            <FormActs :submit="exporting.error ? COMMON.retry : READ.export" :busy-text="READ.exporting" :busy="!!exporting.busy" :error="exporting.error" @submit="doExport" @cancel="exportOpen = false" /></div>
        </Popover>
      </header>
      <div class="rp-stage">
        <div ref="scroller" class="rp-scroll" data-scroll="page">
          <StateBlock v-if="error" kind="error" class="rp-state" :text="error" @retry="$emit('retry')" />
          <StateBlock v-else-if="loading" kind="loading" class="rp-state" />
          <div v-else-if="!written" class="rp-article"><p class="rp-gap"><span>{{ READ.empty }}</span><i aria-hidden="true">·</i>
            <button type="button" class="rp-write" @click="$emit('go', target())">{{ COMMON.goWrite }}</button></p></div>
          <article v-else ref="article" :key="page.key" class="rp-article" :style="{ fontSize: FONT[size] + 'px' }">
            <div class="rp-card ui-one" :class="{ 'rp-card--un': !page.card.name }">{{ cardName(page.card) }}</div>
            <template v-if="page.kind === 'chapter'">
              <div class="rp-no ui-num" aria-hidden="true">{{ page.chapter.no ?? page.chapter.card_no }}</div>
              <h1 class="rp-title" :aria-label="pageTitle(page)">{{ page.chapter.title || chapterNo(page.chapter) }}</h1>
              <div class="rp-bar"></div>
              <StateBlock v-if="body.error" kind="error" :text="body.error" @retry="reload" />
              <StateBlock v-else-if="body.text === null" kind="loading" />
              <template v-else><p v-for="p in paras" :key="p.offset" class="rp-p" :data-offset="p.offset">{{ p.text }}</p>
                <p v-if="!paras.length" class="rp-note">{{ READ.blankChapter }}</p></template>
            </template>
            <template v-else>
              <div v-if="gapNumber(page)" class="rp-no rp-no--gap ui-num" :class="{ 'rp-no--long': gapNumber(page).length > 7 }" aria-hidden="true">{{ gapNumber(page) }}</div>
              <div class="rp-bar"></div>
              <p class="rp-gap" :aria-label="pageTitle(page)"><span>{{ gapText(page) }}</span><i aria-hidden="true">·</i>
                <button type="button" class="rp-write" @click="$emit('go', target())">{{ COMMON.goWrite }}</button></p>
            </template>
            <nav class="rp-turn" :aria-label="READ.turn">
              <button v-if="prev" type="button" class="rp-turn__to" :title="turnTitle(prev)" @click="go(prev)">
                <span>{{ READ.prev }}</span><b :class="{ 'rp-turn__un': prev.kind === 'gap' }">{{ turnTitle(prev) }}</b></button><span v-else></span>
              <button v-if="next" type="button" class="rp-turn__to rp-turn__to--next" :title="turnTitle(next)" @click="go(next)">
                <span>{{ READ.next }}</span><b :class="{ 'rp-turn__un': next.kind === 'gap' }">{{ turnTitle(next) }}</b></button>
              <button v-else type="button" class="rp-turn__to rp-turn__to--next" @click="go(pages[0])"><span>{{ READ.end }}</span><b>{{ READ.first }}</b></button>
            </nav>
          </article>
        </div>
        <ReadToc v-if="tocOpen && pages.length" :toc="toc" :page="page" @go="$emit('update:place', $event)" @close="tocOpen = false" />
      </div>
      <footer class="rp-foot"><template v-if="page && written">
        <i class="rp-progress" :style="{ width: ((at + 1) / pages.length) * 100 + '%' }"></i><span class="ui-one">{{ READ.place(cardName(page.card) + ' · ' + pageTitle(page)) }}</span>
        <span class="ui-sp"></span><span class="rp-keys">{{ READ.keys }}</span></template></footer>
      <ChangeNote v-if="page?.kind === 'chapter' && body.text" :key="page.key" :chapter="page.chapter" :body="body.text" :main="() => main" :article="() => article"
                  :load-people="loadPeople" :record="recordChange" :undo="undoChange" @go="$emit('go', $event)" />
    </main>`,
};
