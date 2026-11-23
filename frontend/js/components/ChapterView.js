import BasisBar from "./BasisBar.js";
import ChapterBody from "./ChapterBody.js";
import PrepareSteps from "./PrepareSteps.js";

// 一章的页面：标题上方是回到故事卡纲视图的链接，然后是标题和章标签、"依据"一行，然后是准备清单或正文框；写到一半时正文框下面是"写到一半停了"一栏。
// 它只显示，写章的动作（接着写、重写、保存）都交给上层。
export default {
  components: { BasisBar, ChapterBody, PrepareSteps },
  props: {
    kicker: { type: String, required: true }, // 标题上方的返回链接文字："← 故事卡 · 卡名"
    backTo: { type: String, required: true }, // 卡的纲视图的路由
    heading: { type: String, required: true },
    status: { type: Object, required: true }, // {text, kind: ai | plain | idle}
    basis: { type: Array, required: true },
    target: { type: Number, default: null },
    steps: { type: Array, default: null }, // 有值时显示准备清单：{list, index}
    paragraphs: { type: Array, default: () => [] },
    paper: { type: Boolean, default: true },
    live: Boolean,
    editable: Boolean,
    raw: { type: String, default: "" },
    save: { type: Function, required: true },
    marks: { type: Array, default: () => [] }, // 线的标记（写作中不传），见 ChapterBody
    staleMarks: { type: Number, default: 0 },
    onRange: { type: Function, default: null },
    goLine: { type: Function, default: null },
    quote: { type: Object, required: true },
    broken: { type: Object, default: null }, // 写到一半停了：{words}
    busy: Boolean, // 另一次写章正在进行：接着写、重写都不能点
  },
  emits: ["jump", "continue", "rewrite", "editing"],
  template: `
    <div class="chapter">
      <header class="doc-head">
        <div class="doc-head__text">
          <router-link class="doc-head__kicker doc-head__back" :to="backTo">{{ kicker }}</router-link>
          <h1 class="doc-head__title">{{ heading }}</h1>
        </div>
        <span class="status" :class="'status--' + status.kind">{{ status.text }}</span>
      </header>

      <BasisBar :items="basis" :target="target" @jump="$emit('jump', $event)" />

      <PrepareSteps v-if="steps" :steps="steps.list" :index="steps.index" />
      <ChapterBody v-else :paragraphs="paragraphs" :paper="paper" :live="live" :editable="editable" :raw="raw" :save="save" :marks="marks" :stale-marks="staleMarks" :on-range="onRange" :go-line="goLine" :quote="quote" @editing="$emit('editing', $event)" />

      <div v-if="broken" class="broken">
        <div class="broken__text">
          <span class="broken__title">写到一半停了</span>
          <span class="broken__sub">已经写出的 {{ broken.words }} 字都保存着，没有丢。</span>
        </div>
        <span class="broken__actions">
          <button type="button" class="soft-btn soft-btn--bold" :disabled="busy" @click="$emit('rewrite')">重新写这一章</button>
          <button type="button" class="btn" :disabled="busy" @click="$emit('continue')">从这里接着写</button>
        </span>
      </div>
    </div>`,
};
