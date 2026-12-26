import { computed, reactive } from "vue";
import { COMMON, PHASES, optionsOf } from "../labels/base.js";
import { EditInPlace, Glyph, Segmented, StateBlock, useTask } from "../ui/index.js";
import ChapterOutline from "./ChapterOutline.js";
import ChapterText from "./ChapterText.js";
import WritingProcess from "./WritingProcess.js";
import { CHAPTER } from "./labels.js";

const AROUND = 2; // 顶行圆号：当前这章前后各列几章

// 看某一章：占内容区。顶行（回到卡、前后几章的圆号、正文｜章纲），标题（第几章、章名、写到哪），
// 出处条（出自哪张阶段卡、哪几步），下面是正文（上面一行写章过程）或章纲。
// 章名、章纲、正文的改动走 perform（等结果）；回卡、换章、去阶段卡各有事件；去看设定、材料发 go；引用、批注发 act。
export default {
  components: { ChapterOutline, ChapterText, EditInPlace, Glyph, Segmented, StateBlock, WritingProcess },
  props: {
    chapter: { type: Object, required: true }, // 章列表里的这一项：{ id, no, title, story, status, words, stepIds }
    chapters: { type: Array, required: true },
    // 这一章单独取的内容：null = 还在读；{ error } = 读失败；否则
    // { chapterId, text, interrupted, process, needs, withheld, techniques, materials }。翻得快时晚到的是上一章的，chapterId 对不上就当成还在读
    detail: { type: Object, default: null },
    views: { type: Array, required: true }, // stageViews：算这一章出自哪张阶段卡、哪几步
    tab: { type: String, default: "text" }, // text | outline
    notes: { type: Array, default: () => [] }, // 见 ChapterText
    perform: { type: Function, required: true },
  },
  emits: ["update:tab", "back", "open-chapter", "open-stage", "go", "act", "retry"],
  setup(props, { emit }) {
    const own = computed(() => (props.detail?.chapterId === props.chapter.id ? props.detail : null));
    const sorted = computed(() => [...props.chapters].sort((a, b) => a.no - b.no));
    const at = computed(() => sorted.value.findIndex((c) => c.id === props.chapter.id));
    const nearby = computed(() => {
      const from = Math.max(0, Math.min(at.value - AROUND, sorted.value.length - AROUND * 2 - 1));
      return sorted.value.slice(from, from + AROUND * 2 + 1);
    });
    const phase = computed(() => own.value?.process?.phase || "");
    const status = computed(() => {
      const c = props.chapter;
      if (phase.value) return PHASES[phase.value];
      const words = (c.words || 0).toLocaleString("en-US");
      if (c.status === "done") return CHAPTER.status.done(words);
      if (c.status === "half") return CHAPTER.status.half(words);
      return CHAPTER.status.none;
    });
    const source = computed(() => {
      const ids = new Set(props.chapter.stepIds || []);
      return props.views.map((v) => ({ view: v, steps: v.steps.filter((s) => ids.has(s.step.id)) })).filter((h) => h.steps.length);
    });
    const tabs = optionsOf(CHAPTER.tabs);
    const textState = computed(() => {
      if (phase.value === "thinking") return "waiting";
      if (phase.value) return phase.value === "writing" ? "writing" : "locked";
      return own.value?.interrupted ? "interrupted" : "";
    });
    const edit = (field) => (text) => props.perform({ type: "edit-chapter", chapterId: props.chapter.id, field, value: text });
    const saveParagraph = (index, value, before) => props.perform({ type: "edit-paragraph", chapterId: props.chapter.id, index, before, value });
    const act = (type, more = {}) => emit("act", { type, chapterId: props.chapter.id, ...more });
    const removing = reactive(useTask());
    return { own, phase, removing, sorted, at, nearby, status, source, tabs, textState, edit, saveParagraph, act, COMMON, CHAPTER };
  },
  template: `
    <section class="ui-card cp-sheet" data-land :aria-label="COMMON.chapter(chapter.no)">
      <div class="cp-sheet__top">
        <button type="button" class="ui-lk ui-lk--s" @click="$emit('back')">{{ CHAPTER.back }}</button><i class="cp-sheet__sep" aria-hidden="true"></i>
        <button type="button" class="ui-arr" :disabled="at <= 0" :aria-label="CHAPTER.prev" :title="CHAPTER.prev" @click="$emit('open-chapter', sorted[at - 1].id)">‹</button>
        <button v-for="c in nearby" :key="c.id" type="button" class="cp-num" :class="['cp-num--' + c.status, { 'cp-num--cur': c.id === chapter.id }]"
                :aria-current="c.id === chapter.id ? 'true' : null" :aria-label="COMMON.chapter(c.no)" :title="c.title" @click="c.id !== chapter.id && $emit('open-chapter', c.id)"><i>{{ c.no }}</i></button>
        <button type="button" class="ui-arr" :disabled="at >= sorted.length - 1" :aria-label="CHAPTER.next" :title="CHAPTER.next" @click="$emit('open-chapter', sorted[at + 1].id)">›</button>
        <span class="ui-sp"></span>
        <button type="button" class="ui-lk ui-lk--s ui-lk--del" :disabled="!!phase || !!removing.busy" @click="removing.run(() => perform({ type: 'remove-chapter', chapterId: chapter.id }))">{{ COMMON.remove }}</button>
        <Segmented :model-value="tab" :options="tabs" :label="CHAPTER.tabLabel" @update:model-value="$emit('update:tab', $event)" />
      </div>
      <div class="cp-sheet__body" data-scroll="list">
        <div class="cp-sheet__title">
          <span class="cp-sheet__no">{{ COMMON.chapter(chapter.no) }}</span>
          <EditInPlace class="cp-sheet__rename" :keep="'chapter:' + chapter.id + '/title'" :value="chapter.title || ''" :label="CHAPTER.name" :placeholder="COMMON.unnamed" :save="edit('title')" :max="40" work>
            <template #view="{ edit }">
            <h2 class="cp-sheet__name" :title="chapter.title">{{ chapter.title || COMMON.unnamed }}</h2>
            <button type="button" class="ui-icon ui-icon--s" :aria-label="COMMON.rename" :title="COMMON.rename" @click="edit"><Glyph name="edit" /></button></template></EditInPlace>
          <span class="cp-sheet__status">{{ status }}</span>
        </div>
        <div class="cp-srcbar">
          <span class="cp-srcbar__lab">{{ CHAPTER.from }}</span>
          <span v-if="!source.length" class="cp-srcbar__lab">{{ CHAPTER.noSource }}</span>
          <template v-for="h in source" :key="h.view.stage.id">
            <button type="button" class="cp-srcbar__stage" @click="$emit('open-stage', h.view.stage.id)"><i class="cp-srcbar__pic" aria-hidden="true"></i><span>{{ h.view.label }}</span>
              <b class="ui-one">{{ h.view.stage.name }}</b></button>
            <button v-for="s in h.steps" :key="s.step.id" type="button" class="cp-srcbar__step" :title="s.step.event || s.step.choice" @click="$emit('open-stage', h.view.stage.id)">
              <b>{{ COMMON.step(s.no) }}</b><span class="ui-one">{{ s.step.event || s.step.choice }}</span></button>
          </template>
        </div>

        <StateBlock v-if="!own" kind="loading" />
        <StateBlock v-else-if="own.error" kind="error" :text="own.error" @retry="$emit('retry')" />
        <template v-else-if="tab === 'text'">
          <WritingProcess v-if="own.process" :key="chapter.id" :process="own.process" />
          <ChapterText :chapter-id="chapter.id" :text="own.text" :state="textState" :notes="notes" :save="saveParagraph"
                       @quote="act('quote', { what: 'paragraph', ...$event })" @note="act('annotate', $event)" />
        </template>
        <ChapterOutline v-else :key="chapter.id" :chapter-id="chapter.id" :story="chapter.story || ''" :written="chapter.status !== 'none'" :needs="own.needs"
                        :withheld="own.withheld" :techniques="own.techniques" :materials="own.materials" :save="edit('story')" @go="$emit('go', $event)" />
      </div>
    </section>`,
};
