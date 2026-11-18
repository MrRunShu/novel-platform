import { computed, ref, watch } from "vue";
import { errorText } from "../api.js";
import { copyText } from "../clipboard.js";
import { useLeaveGuard } from "../leaveGuard.js";
import { setQuote } from "../stores/chat.js";
import ContextMenu from "./ContextMenu.js";

// 章的正文框：稿纸色的大框，框头有"高级"（框出 AI 写的段落）和"修改"（变成未渲染的原文）；
// 拖选文字后右键有"引用、复制"。写作中（live）只显示，段落逐段出现，最后一段末尾有闪动的光标。
export default {
  components: { ContextMenu },
  emits: ["editing"], // 进出修改状态：上层要在修改时收起底部操作条
  props: {
    paragraphs: { type: Array, required: true }, // [{text, author}]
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

    const hasUser = computed(() => props.paragraphs.some((p) => p.author === "user"));
    const view = computed(() =>
      props.paragraphs.map((p, i) => ({
        ...p,
        mark: showAi.value && !editing.value ? (p.author === "ai" ? "ai" : "mine") : "",
        last: props.live && i === props.paragraphs.length - 1,
      })),
    );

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

    return { showAi, editing, draft, busy, error, menu, hasUser, view, startEdit, doSave, onContext, doQuote, doCopy };
  },
  template: `
    <section class="cbody" :class="{ 'cbody--plain': !paper }" aria-label="本章正文">
      <div class="cbody__head">
        <span class="cbody__title">本章正文
          <template v-if="showAi && !editing">
            <span class="legend"><span class="legend__sw legend__sw--ai"></span>AI 写的</span>
            <span v-if="hasUser" class="legend"><span class="legend__sw legend__sw--mine"></span>你改的</span>
          </template>
        </span>
        <span v-if="editing" class="cbody__tools">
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
        <p v-for="(p, i) in view" :key="i" class="cbody__p" :class="p.mark && 'cbody__p--' + p.mark">{{ p.text }}<span v-if="p.last" class="caret" aria-hidden="true"></span></p>
      </article>

      <template v-else>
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
