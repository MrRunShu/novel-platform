import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { errorText } from "../api.js";
import { copyText } from "../clipboard.js";
import { useLeaveGuard } from "../leaveGuard.js";
import { LABELS, LINES } from "../labels.js";
import { lineVars } from "../lines/lineColors.js";
import { selectedSpan } from "../lines/selectedSpan.js";
import { markParagraph } from "../lines/markSegments.js";
import { setQuote } from "../stores/chat.js";
import { uiScale } from "../uiScale.js";
import ConfirmDialog from "./ConfirmDialog.js";
import ContextMenu from "./ContextMenu.js";
import MarkPicker from "./lines/MarkPicker.js";
import RangeBar from "./lines/RangeBar.js";

// 章的正文框：稿纸色的大框，框头有"高级"（框出 AI 写的段落）和"修改"（变成未渲染的原文）；
// 拖选文字后右键有"引用、复制"。写作中（live）只显示，段落逐段出现，最后一段末尾有闪动的光标。
// "高级"打开时，线的标记画在 AI 底色之上：线色下划线加淡底，段尾一个"线名 · 种类"小标签（只是显示，不在正文里）；
// 点一处弹小框，框里可以"改范围"（用鼠标在正文里重新选一段，可以跨段）和"删掉标记"（确认后同时删线库里的记录）。写作中（live）不传 marks。
// "高级"打开时，选中一段字会弹"把这段标成线"（MarkPicker）；高级关闭、修改、写作中、改范围时不弹，这些状态一出现就收起弹层和删除确认。
export default {
  components: { ConfirmDialog, ContextMenu, MarkPicker, RangeBar },
  emits: ["editing"], // 进出修改状态：上层要在修改时收起底部操作条
  props: {
    paragraphs: { type: Array, required: true }, // [{text, author, offset}]，offset 是这一段在章正文里的起点
    marks: { type: Array, default: () => [] }, // 线的标记 [{record_id, line_id, line_name, serial, plants, closes_seed, closes_line, text, start, end}]，位置已是 UTF-16 下标
    staleMarks: { type: Number, default: 0 }, // 位置对不上、画不出来的记录条数
    onRange: { type: Function, default: null }, // (记录 id, 起点, 终点) => Promise：存改过的范围；没有就不给"改范围"
    goLine: { type: Function, default: null }, // (线 id) => 去线库看这条线
    loadLines: { type: Function, default: null }, // () => Promise<书里的线>：选字标线时选线用
    loadSeeds: { type: Function, default: null }, // () => Promise<没收的伏笔>：「收了什么」选一笔伏笔时用
    onMark: { type: Function, default: null }, // ({line_id, note, plants, closes, start, end, text}) => Promise：新建一条记录；位置是 UTF-16 下标；没给就没有选字标线
    onUnmark: { type: Function, default: null }, // (记录 id, 线 id) => Promise：删掉标记；没给就没有"删掉标记"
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
    const range = ref(null); // 正在改范围的那条标记；null 表示没在改
    const rangeSel = ref(null); // 改范围时用户选中的新范围：{start, end, text, anchor}，见 lines/selectedSpan.js

    const hasUser = computed(() => props.paragraphs.some((p) => p.author === "user"));
    const showMarks = computed(() => showAi.value && !editing.value && !props.live);
    const view = computed(() =>
      props.paragraphs.map((p, i) => ({
        ...p,
        mark: showAi.value && !editing.value && p.author !== "ai" ? "mine" : "", // 高级里只有"你改的"段落有底色，AI 写的段落照普通样子画，不整段涂黄
        last: props.live && i === props.paragraphs.length - 1,
        ...(showMarks.value ? markParagraph(p, props.marks) : {}),
      })),
    );
    const layers = (marks) => lineVars(marks[0].serial) + (marks[1] ? lineVars(marks[1].serial, "o") : ""); // 最多画两层，第三层起只在小框里列出

    // 点一处：拖选文字（要引用、复制）时不弹
    function openPop(e, segment) {
      if (range.value) return;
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
    const doGoLine = (m) => {
      pop.value = null;
      props.goLine?.(m.line_id);
    };
    const onEsc = (e) => e.key === "Escape" && ((pop.value = null), (picker.value = null), cancelRange());
    onMounted(() => document.addEventListener("keydown", onEsc));
    onBeforeUnmount(() => document.removeEventListener("keydown", onEsc));

    // ---- 选中文字标成线 ----
    const article = ref(null);
    const picker = ref(null); // 选中的字：{start, end, text, anchor}
    const del = ref(null); // 等确认的删除：{mark, shared}，shared 为真表示这条记录还在别的线上
    const delBusy = ref(false);
    const delError = ref("");
    const canPick = computed(() => !!props.onMark && showMarks.value && !range.value);
    // 鼠标松开、Shift 或方向键松开时看一次选区；弹层、小框、确认框里的操作不算。等一拍，浏览器才把选区定下来
    // 选区去哪：改范围时是新范围（rangeSel），否则是"标成线"（picker）；两者的换算是同一个 selectedSpan
    function onSelectEnd(e) {
      if (e.type === "keyup" && e.key !== "Shift" && !e.key.startsWith("Arrow")) return;
      if (e.target.closest?.(".mkpick, .mpop, .rngbar, dialog") || !(canPick.value || range.value)) return;
      setTimeout(() => {
        const span = article.value ? selectedSpan(article.value, props.paragraphs, props.raw) : null;
        if (range.value) rangeSel.value = span;
        else if (canPick.value) {
          picker.value = span;
          if (span) pop.value = null;
        }
      }, 0);
    }
    onMounted(() => ["mouseup", "keyup"].forEach((t) => document.addEventListener(t, onSelectEnd)));
    onBeforeUnmount(() => ["mouseup", "keyup"].forEach((t) => document.removeEventListener(t, onSelectEnd)));
    async function submitMark(entry) {
      const mine = picker.value; // 提交过程中用户可能又选了别的字：只关自己这一个
      await props.onMark({ ...entry, start: mine.start, end: mine.end, text: mine.text });
      if (picker.value === mine) picker.value = null;
    }
    function askDelete(m) {
      del.value = { mark: m, shared: props.marks.some((x) => x.record_id === m.record_id && x.line_id !== m.line_id) };
      delError.value = "";
      pop.value = null;
    }
    async function doDelete() {
      delBusy.value = true;
      delError.value = "";
      try {
        await props.onUnmark(del.value.mark.record_id, del.value.mark.line_id);
        del.value = null;
      } catch (e) {
        delError.value = errorText(e);
      } finally {
        delBusy.value = false;
      }
    }
    // 高级关了、进修改、开始写、正文变了：选字弹层、点一处的小框、删除确认和改范围都已经对不上，收起
    watch([showMarks, () => props.raw], () => {
      picker.value = pop.value = del.value = null;
      cancelRange();
    });

    function startRange(m) {
      range.value = m;
      rangeSel.value = picker.value = pop.value = null;
    }
    function cancelRange() {
      if (!range.value) return;
      range.value = rangeSel.value = null;
      window.getSelection?.()?.removeAllRanges(); // 选中的字不留在页面上
    }
    async function submitRange(start, end) {
      await props.onRange(range.value.record_id, start, end);
      cancelRange();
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
      L: LABELS.marks, LINES, article, canPick, picker, del, delBusy, delError, submitMark, askDelete, doDelete, pop, range, lineVars, layers, openPop, popStyle, doGoLine, startRange, cancelRange, rangeSel, submitRange,
    };
  },
  template: `
    <section class="cbody" :class="{ 'cbody--plain': !paper, 'cbody--ranging': range }" aria-label="本章正文">
      <div class="cbody__head" :class="{ 'cbody__head--range': range }">
        <span class="cbody__title">本章正文
          <template v-if="showAi && !editing && !range">
            <span v-if="hasUser" class="legend"><span class="legend__sw legend__sw--mine"></span>你改的</span>
            <span v-if="marks.length && !live" class="legend"><span class="legend__sw legend__sw--mark"></span>{{ L.legend }}</span>
            <span v-if="staleMarks && !live" class="legend">{{ L.stale(staleMarks) }}</span>
          </template>
        </span>
        <span v-if="range" class="cbody__tools cbody__tools--range">
          <span class="cbody__range-hint">{{ L.hint }}</span>
          <button type="button" class="soft-btn" @click="cancelRange">{{ L.cancel }}</button>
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
      <article v-if="!editing" ref="article" class="cbody__text" :aria-live="live ? 'polite' : null" :aria-busy="live ? 'true' : null" @contextmenu="onContext">
        <p v-for="(p, i) in view" :key="i" class="cbody__p" :class="p.mark && 'cbody__p--' + p.mark">
          <template v-if="p.segments">
            <template v-for="(g, k) in p.segments" :key="k">
              <span v-if="g.marks.length" class="mk" :class="{ 'mk--two': g.marks.length > 1 }" :style="layers(g.marks)" role="button" tabindex="0" @click="openPop($event, g)" @keydown.enter.prevent="openPop($event, g)">{{ g.text }}</span>
              <template v-else>{{ g.text }}</template>
            </template>
          </template>
          <template v-else>{{ p.text }}</template>
          <span v-for="t in p.tags" :key="t.key" class="mtag" :style="lineVars(t.serial)">{{ L.title(t.line_name) }}</span>
          <span v-if="p.last" class="caret" aria-hidden="true"></span>
        </p>
      </article>

      <template v-if="pop && !range">
        <div class="ctx__veil" @click="pop = null"></div>
        <div class="mpop" role="dialog" :aria-label="L.popup" :style="popStyle">
          <div v-for="m in pop.marks" :key="m.record_id + m.line_id" class="mpop__item" :style="lineVars(m.serial)">
            <div class="mpop__head"><span class="mpop__dot" aria-hidden="true"></span><span class="mpop__title">{{ L.title(m.line_name) }}</span></div>
            <p v-for="(text, k) in LINES.marksOf(m)" :key="k" class="mpop__quote rec__rel">{{ text }}</p>
            <p class="mpop__quote">{{ L.quote(m.text) }}</p>
            <div class="mpop__acts">
              <button v-if="onRange" type="button" class="soft-btn soft-btn--bold mpop__btn" @click="startRange(m)">{{ L.range }}</button>
              <button v-if="goLine" type="button" class="soft-btn soft-btn--bold mpop__btn" @click="doGoLine(m)">{{ L.goLine }}</button>
              <button v-if="onUnmark" type="button" class="soft-btn soft-btn--bold soft-btn--warm mpop__btn" @click="askDelete(m)">{{ L.remove }}</button>
            </div>
          </div>
        </div>
      </template>

      <MarkPicker v-if="picker && canPick" :key="picker.start + ':' + picker.end" :span="picker" :marks="marks" :load-lines="loadLines" :load-seeds="loadSeeds" :submit="submitMark" @cancel="picker = null" />
      <RangeBar v-if="range && rangeSel" :key="rangeSel.start + ':' + rangeSel.end" :span="rangeSel" :mark="range" :marks="marks" :submit="submitRange" @cancel="cancelRange" />
      <ConfirmDialog v-if="del" warm :title="L.removeAsk.title" :message="del.shared ? L.removeAsk.shared(del.mark.line_name) : L.removeAsk.message" :confirm-label="L.removeAsk.ok" :busy="delBusy" :error="delError" @confirm="doDelete" @cancel="del = null" />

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
