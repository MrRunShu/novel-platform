import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { errorText } from "../api.js";
import { copyText } from "../clipboard.js";
import { useLeaveGuard } from "../leaveGuard.js";
import { LABELS } from "../labels.js";
import { lineVars } from "../lines/lineColors.js";
import { markParagraph, paragraphOfMark, rangeBounds, sentenceRange, splitSentences, toggleSentence } from "../lines/markSegments.js";
import { setQuote } from "../stores/chat.js";
import { uiScale } from "../uiScale.js";
import ContextMenu from "./ContextMenu.js";

// 章的正文框：稿纸色的大框，框头有"高级"（框出 AI 写的段落）和"修改"（变成未渲染的原文）；
// 拖选文字后右键有"引用、复制"。写作中（live）只显示，段落逐段出现，最后一段末尾有闪动的光标。
// "高级"打开时，线的标记画在 AI 底色之上：线色下划线加淡底，段尾一个"线名 · 种类"小标签（只是显示，不在正文里）；
// 点一处弹小框，框里可以"改范围"：这一段按句子拆开，点句子增减，要连着选。写作中（live）不传 marks。
export default {
  components: { ContextMenu },
  emits: ["editing"], // 进出修改状态：上层要在修改时收起底部操作条
  props: {
    paragraphs: { type: Array, required: true }, // [{text, author, offset}]，offset 是这一段在章正文里的起点
    marks: { type: Array, default: () => [] }, // 线的标记 [{record_id, line_id, line_name, serial, kind, text, start, end}]，位置已是 UTF-16 下标
    staleMarks: { type: Number, default: 0 }, // 位置对不上、画不出来的记录条数
    onRange: { type: Function, default: null }, // (记录 id, 起点, 终点) => Promise：存改过的范围；没有就不给"改范围"
    goLine: { type: Function, default: null }, // (线 id) => 去线库看这条线
    paper: { type: Boolean, default: true }, // 稿纸黄；有人改过就是中性灰
    live: Boolean,
    editable: Boolean,
    raw: { type: String, default: "" }, // 修改时文本框里的原文
    save: { type: Function, required: true }, // (原文) => Promise
    quote: { type: Object, required: true }, // {ref, lead}：引用带给聊天的 ref 和前缀（"第 2 章"）
  },
  setup(props, { emit }) {
    const showAi = ref(false);
    const editing = ref(false);
    watch(editing, (v) => emit("editing", v));
    const draft = ref("");
    let original = ""; // 进入修改时的原文：框里的字和它不同才算"有没保存的改动"
    const busy = ref(false);
    const error = ref("");
    const menu = ref(null); // {x, y, text}
    const pop = ref(null); // 点一处弹出的小框：{x, y, marks}，marks 是盖着这一处的全部标记
    const range = ref(null); // 正在改范围：{mark, para, sentences, first, span}，span 和 first 是 [首句, 末句]

    const hasUser = computed(() => props.paragraphs.some((p) => p.author === "user"));
    const showMarks = computed(() => showAi.value && !editing.value && !props.live);
    const view = computed(() =>
      props.paragraphs.map((p, i) => ({
        ...p,
        mark: showAi.value && !editing.value ? (p.author === "ai" ? "ai" : "mine") : "",
        last: props.live && i === props.paragraphs.length - 1,
        // 改范围的那一段按句子拆开，别的段照常画标记
        ...(range.value?.para === i ? { sentences: range.value.sentences } : showMarks.value ? markParagraph(p, props.marks) : {}),
      })),
    );
    const layers = (marks) => lineVars(marks[0].serial) + (marks[1] ? lineVars(marks[1].serial, "o") : ""); // 最多画两层，第三层起只在小框里列出

    // 点一处：拖选文字（要引用、复制）时不弹
    function openPop(e, segment) {
      if (String(window.getSelection?.() ?? "").trim()) return;
      const at = e.currentTarget.getBoundingClientRect();
      pop.value = { x: e.clientX || at.left, y: e.clientY || at.bottom, marks: segment.marks };
    }
    // 小框贴在点的地方；坐标是屏幕像素，left / top 在缩放后的 CSS 像素里，要先除以缩放（同 ContextMenu）
    const popStyle = computed(() => {
      const scale = uiScale();
      const left = Math.max(8, Math.min(pop.value.x / scale, window.innerWidth / scale - 308));
      return { left: left + "px", top: Math.max(8, Math.min(pop.value.y / scale + 14, window.innerHeight / scale - 240)) + "px" };
    });
    const canRange = (m) => !!props.onRange && paragraphOfMark(props.paragraphs, m) >= 0;
    const doGoLine = (m) => {
      pop.value = null;
      props.goLine?.(m.line_id);
    };
    const onEsc = (e) => e.key === "Escape" && (pop.value = null);
    onMounted(() => document.addEventListener("keydown", onEsc));
    onBeforeUnmount(() => document.removeEventListener("keydown", onEsc));

    function startRange(m) {
      const para = paragraphOfMark(props.paragraphs, m);
      const sentences = splitSentences(props.paragraphs[para].text);
      const first = sentenceRange(sentences, props.paragraphs[para], m);
      range.value = { mark: m, para, sentences, first, span: first };
      pop.value = null;
      error.value = "";
    }
    const toggle = (k) => (range.value.span = toggleSentence(range.value.span, k));
    const inRange = (k) => k >= range.value.span[0] && k <= range.value.span[1];
    const cancelRange = () => {
      range.value = null;
      error.value = "";
    };
    async function doneRange() {
      const r = range.value;
      if (r.span.join() === r.first.join()) return cancelRange();
      const { start, end } = rangeBounds(props.paragraphs[r.para], r.sentences, r.span);
      busy.value = true;
      error.value = "";
      try {
        await props.onRange(r.mark.record_id, start, end);
        range.value = null;
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }

    function startEdit() {
      draft.value = original = props.raw;
      error.value = "";
      editing.value = true;
      menu.value = null;
    }
    // 保存失败：错误留在框下面，同时抛出去（离开前的"保存并离开"据此不离开）
    async function persist() {
      busy.value = true;
      error.value = "";
      try {
        await props.save(draft.value);
        editing.value = false;
      } catch (e) {
        error.value = errorText(e);
        throw e;
      } finally {
        busy.value = false;
      }
    }
    const doSave = () => persist().catch(() => {});

    useLeaveGuard(() =>
      editing.value && draft.value !== original
        ? { title: "这一章有改动还没保存", message: "离开后，这些改动会丢掉。", keepLabel: "保存并离开", dropLabel: "不保存，直接离开", keep: persist, drop: async () => {} }
        : null,
    );

    // 只在真的选了字时才用自己的菜单，没选字就让浏览器的默认菜单出来
    function onContext(e) {
      const text = String(window.getSelection?.() ?? "").trim();
      if (!text) return;
      e.preventDefault();
      menu.value = { x: e.clientX, y: e.clientY, text };
    }
    const doQuote = () => {
      setQuote({ ref: props.quote.ref, text: `${props.quote.lead} · “${menu.value.text}”` });
      menu.value = null;
    };
    async function doCopy() {
      await copyText(menu.value.text);
      menu.value = null;
    }

    return {
      showAi, editing, draft, busy, error, menu, hasUser, view, startEdit, doSave, onContext, doQuote, doCopy,
      L: LABELS.marks, pop, range, lineVars, layers, openPop, popStyle, canRange, doGoLine, startRange, toggle, inRange, cancelRange, doneRange,
    };
  },
  template: `
    <section class="cbody" :class="{ 'cbody--plain': !paper }" aria-label="本章正文">
      <div class="cbody__head" :class="{ 'cbody__head--range': range }">
        <span class="cbody__title">本章正文
          <template v-if="showAi && !editing && !range">
            <span class="legend"><span class="legend__sw legend__sw--ai"></span>AI 写的</span>
            <span v-if="hasUser" class="legend"><span class="legend__sw legend__sw--mine"></span>你改的</span>
            <span v-if="marks.length && !live" class="legend"><span class="legend__sw legend__sw--mark"></span>{{ L.legend }}</span>
            <span v-if="staleMarks && !live" class="legend">{{ L.stale(staleMarks) }}</span>
          </template>
        </span>
        <span v-if="range" class="cbody__tools cbody__tools--range">
          <span class="cbody__range-hint">{{ L.hint }}</span>
          <button type="button" class="soft-btn" :disabled="busy" @click="cancelRange">{{ L.cancel }}</button>
          <button type="button" class="soft-btn soft-btn--deep" :disabled="busy" @click="doneRange">{{ L.done }}</button>
        </span>
        <span v-else-if="editing" class="cbody__tools">
          <button type="button" class="soft-btn" :disabled="busy" @click="editing = false">取消</button>
          <button type="button" class="soft-btn soft-btn--deep" :disabled="busy" @click="doSave">保存</button>
        </span>
        <span v-else-if="!live" class="cbody__tools">
          <button type="button" class="soft-btn soft-btn--bold" :class="{ 'soft-btn--ai': showAi }" :aria-pressed="showAi" @click="showAi = !showAi">高级</button>
          <button v-if="editable" type="button" class="soft-btn soft-btn--bold" @click="startEdit">修改</button>
        </span>
      </div>

      <!-- 写作中 aria-busy：读屏软件不逐字（逐段）念新长出来的字，写完由页面的状态提示一次告知 -->
      <article v-if="!editing" class="cbody__text" :aria-live="live ? 'polite' : null" :aria-busy="live ? 'true' : null" @contextmenu="onContext">
        <p v-for="(p, i) in view" :key="i" class="cbody__p" :class="p.mark && 'cbody__p--' + p.mark">
          <template v-if="p.sentences">
            <span v-for="(s, k) in p.sentences" :key="k" class="mk mk--sent" :class="{ 'mk--out': !inRange(k) }" :style="lineVars(range.mark.serial)" role="button" tabindex="0" @click="toggle(k)" @keydown.enter.prevent="toggle(k)">{{ s.text }}</span>
          </template>
          <template v-else-if="p.segments">
            <template v-for="(g, k) in p.segments" :key="k">
              <span v-if="g.marks.length" class="mk" :class="{ 'mk--two': g.marks.length > 1 }" :style="layers(g.marks)" role="button" tabindex="0" @click="openPop($event, g)" @keydown.enter.prevent="openPop($event, g)">{{ g.text }}</span>
              <template v-else>{{ g.text }}</template>
            </template>
          </template>
          <template v-else>{{ p.text }}</template>
          <span v-for="t in p.tags" :key="t.key" class="mtag" :style="lineVars(t.serial)">{{ L.title(t.line_name, t.kind) }}</span>
          <span v-if="p.last" class="caret" aria-hidden="true"></span>
        </p>
      </article>
      <p v-if="error && range" class="form-error" role="alert">{{ error }}</p>

      <template v-if="pop && !range">
        <div class="ctx__veil" @click="pop = null"></div>
        <div class="mpop" role="dialog" :aria-label="L.popup" :style="popStyle">
          <div v-for="m in pop.marks" :key="m.record_id + m.line_id" class="mpop__item" :style="lineVars(m.serial)">
            <div class="mpop__head"><span class="mpop__dot" aria-hidden="true"></span><span class="mpop__title">{{ L.title(m.line_name, m.kind) }}</span></div>
            <p class="mpop__quote">{{ L.quote(m.text) }}</p>
            <div class="mpop__acts">
              <button type="button" class="soft-btn soft-btn--bold mpop__btn" :disabled="!canRange(m)" @click="startRange(m)">{{ L.range }}</button>
              <button v-if="goLine" type="button" class="soft-btn soft-btn--bold mpop__btn" @click="doGoLine(m)">{{ L.goLine }}</button>
            </div>
            <p v-if="onRange && !canRange(m)" class="mpop__note">{{ L.crossParagraphs }}</p>
          </div>
        </div>
      </template>

      <template v-if="editing">
        <textarea v-model="draft" class="cbody__editor" aria-label="修改本章正文（未渲染的原文）"></textarea>
        <span class="cbody__hint">这是未渲染的原文：段与段之间空一行，保存后重新渲染。</span>
        <p v-if="error" class="form-error" role="alert">{{ error }}</p>
      </template>

      <ContextMenu v-if="menu" :x="menu.x" :y="menu.y" @close="menu = null">
        <button type="button" role="menuitem" class="ctx__item" @click="doQuote">引用</button>
        <button type="button" role="menuitem" class="ctx__item" @click="doCopy">复制</button>
      </ContextMenu>
    </section>`,
};
