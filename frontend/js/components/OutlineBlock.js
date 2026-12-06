import { computed, nextTick, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { errorText } from "../api.js";
import { autoGrow } from "../autogrow.js";
import { snippet } from "../format.js";
import { renderMarkdown } from "../markdown.js";
import { setQuote } from "../stores/chat.js";
import FoldRows from "./FoldRows.js";

// 纲块：预览短，双击（或 Enter、点"展开"）展开成整页；设定、派系介绍、人物、卷纲和故事卡纲都用它。
// text 是编辑框里的原文，也是 save 收到的文本；shown 是渲染出来给人看的部分（不传就是 text）。
export default {
  components: { FoldRows },
  directives: { autoGrow },
  props: {
    title: { type: String, required: true },
    kicker: { type: String, default: "" }, // 展开页标题上方的小字（类别等）
    note: { type: String, default: "" }, // 预览左上标题后面的一句说明（只在预览里出现）
    text: { type: String, default: "" },
    shown: { type: String, default: null },
    preview: { type: String, default: null }, // 预览里放的文字（后端给的核心一两句）；不传就用 shown
    second: { type: String, default: null }, // 给了（哪怕是空串）预览就是两段式：preview 当第一行大字，一条细线，下面 secondLabel 加这段文字（最多四行）；不传预览不变
    secondLabel: { type: String, default: "" },
    tags: { type: Array, default: () => [] },
    target: { type: String, required: true }, // 引用时带给聊天的 ref
    save: { type: Function, required: true }, // (text) => Promise
    folds: { type: Boolean, default: false }, // 每行"小标题：内容"的设定：预览里不画 Markdown，画成一行行折叠行（FoldRows）
    aiWritten: { type: Boolean, default: false }, // 预览标题旁多一个"AI 写的"标签
    expanded: { type: Boolean, default: false },
    accent: { type: String, default: "graphite" }, // 点缀色：forest | camel | graphite，对应 .block--<accent>
    onFocusMode: Function, // 给了就在预览右上多一个"聚焦模式"按钮（故事卡纲用；设定、卷纲不传）
    startEditing: { type: Boolean, default: false }, // 一出现就展开并进入编辑态（整卷页行菜单的"修改"，地址里 ?edit=1）
    collapseTo: { type: String, default: "" }, // 这一页本身就是整页展开态：点"收起"回到这个路由，而不是折成预览
  },
  emits: ["update:expanded", "edit-started"],
  setup(props, { emit }) {
    const router = useRouter();
    const open = ref(props.expanded);
    watch(() => props.expanded, (v) => (open.value = v));
    const editing = ref(false);
    const draft = ref("");
    const busy = ref(false);
    const error = ref("");

    const shownText = computed(() => props.shown ?? props.text);
    const previewText = computed(() => props.preview ?? shownText.value);
    // 渲染是异步的，有没有内容要看原文，不能看 html（否则会闪一下"还没有内容"）
    function useRendered(source) {
      const html = ref("");
      watch(
        source,
        async (t) => {
          const rendered = t.trim() ? await renderMarkdown(t) : "";
          if (t === source.value) html.value = rendered; // 慢的渲染不能盖掉新的
        },
        { immediate: true },
      );
      return html;
    }
    const html = useRendered(shownText);
    const previewHtml = useRendered(previewText);
    const hasText = computed(() => !!shownText.value.trim());
    const hasPreview = computed(() => !!previewText.value.trim());

    const previewEl = ref(null);
    const cut = ref(false);
    watch([previewHtml, open], async () => {
      await nextTick();
      const el = previewEl.value;
      cut.value = !!el && el.scrollHeight > el.clientHeight + 1;
    });

    function setOpen(v) {
      if (!v && props.collapseTo) return router.push(props.collapseTo);
      open.value = v;
      if (!v) editing.value = false;
      emit("update:expanded", v);
    }
    const quote = () => setQuote({ ref: props.target, text: `${props.title} · “${snippet(shownText.value)}”` });
    function startEdit() {
      draft.value = props.text;
      error.value = "";
      editing.value = true;
    }
    async function doSave() {
      busy.value = true;
      error.value = "";
      try {
        await props.save(draft.value);
        editing.value = false;
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }

    if (props.startEditing) {
      setOpen(true);
      startEdit();
      emit("edit-started");
    }

    return { open, editing, draft, busy, error, shownText, html, previewHtml, hasText, hasPreview, previewEl, cut, setOpen, quote, startEdit, doSave };
  },
  template: `
    <section v-if="!open" class="block block--preview lit" :class="'block--' + accent" tabindex="0" :aria-label="title + '，双击或按 Enter 展开'"
             @dblclick="setOpen(true)" @keydown.enter.self="setOpen(true)">
      <div class="block__bar">
        <span class="block__lead">
          <span class="block__label">{{ title }}<template v-if="note">　{{ note }}</template>　· 双击展开</span>
          <span v-if="aiWritten" class="pill-tag pill-tag--ai">AI 写的</span>
        </span>
        <span class="block__actions">
          <button v-if="onFocusMode" type="button" class="soft-btn" title="逐章细看、直接改章表" @click.stop="onFocusMode">聚焦模式</button>
          <button type="button" class="soft-btn" @click.stop="setOpen(true)">展开</button>
          <button type="button" class="soft-btn soft-btn--bold" @click.stop="quote">引用</button>
        </span>
      </div>
      <FoldRows v-if="folds && hasText" :text="shownText" :label="title + '的各节'" />
      <div v-else-if="hasPreview" ref="previewEl" class="md md--preview block__preview" :class="{ 'block__preview--cut': cut, 'block__preview--core': second !== null }" v-html="previewHtml"></div>
      <p v-else class="block__none">还没有内容。双击展开后点「修改」自己写。</p>
      <template v-if="second">
        <div class="block__rule" aria-hidden="true"></div>
        <div class="block__second">
          <span class="block__label">{{ secondLabel }}</span>
          <p class="block__second-text">{{ second }}</p>
        </div>
      </template>
    </section>

    <section v-else class="block">
      <header class="doc-head block__head">
        <div class="doc-head__text">
          <span v-if="kicker" class="doc-head__kicker">{{ kicker }}</span>
          <h1 class="doc-head__title">{{ title }}</h1>
        </div>
        <div class="block__actions">
          <template v-if="!editing">
            <button type="button" class="soft-btn" @click="setOpen(false)">收起</button>
            <button type="button" class="soft-btn soft-btn--bold" @click="quote">引用</button>
            <button type="button" class="soft-btn soft-btn--bold" @click="startEdit">修改</button>
          </template>
          <template v-else>
            <button type="button" class="soft-btn" :disabled="busy" @click="editing = false">取消</button>
            <button type="button" class="soft-btn soft-btn--deep" :disabled="busy" @click="doSave">保存</button>
          </template>
        </div>
      </header>
      <div v-if="tags.length" class="block__tags"><span v-for="t in tags" :key="t" class="pill-tag">{{ t }}</span></div>
      <textarea v-if="editing" v-model="draft" v-auto-grow class="block__editor" aria-label="修改"></textarea>
      <article v-else-if="hasText" class="md block__md"><FoldRows v-if="folds" :text="shownText" :label="title + '的各节'" all-open /><div v-else v-html="html"></div><slot name="after"></slot></article>
      <div v-else class="empty-box">
        <span class="empty-box__title">还没有内容</span>
        <span class="empty-box__hint">点右上的「修改」自己写，或者让右边的 AI 帮你写。</span>
      </div>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </section>`,
};
