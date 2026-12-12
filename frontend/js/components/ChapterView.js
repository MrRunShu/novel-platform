import { ref } from "vue";
import BasisBar from "./BasisBar.js";
import ChapterBody from "./ChapterBody.js";
import IdeaFold from "./IdeaFold.js";
import ChapterPending from "./lines/ChapterPending.js";
import PrepareSteps from "./PrepareSteps.js";
import InlineName from "./InlineName.js";
import RequestView from "./RequestView.js";
import { chapterTitleProblem } from "../chapterInfo.js";
import { LABELS, REQUESTS } from "../labels.js";

// 一章的页面：标题上方是回到故事卡纲视图的链接，然后是标题和章标签、"依据"一行，然后是准备清单或正文框；写到一半时正文框下面是"写到一半停了"一栏。
// 正文上方：写完后检测发现没有停在计划的章末时有一条横幅（不拦、不自动重写）。正文框之后是这一章的"待确认"条（给了 proposals 才有）。
// 它只显示，写章的动作（接着写、重写、保存）都交给上层。
export default {
  components: { BasisBar, ChapterBody, ChapterPending, IdeaFold, InlineName, PrepareSteps, RequestView },
  props: {
    kicker: { type: String, required: true }, // 标题上方的返回链接文字："← 故事卡 · 卡名"
    backTo: { type: String, required: true }, // 卡的纲视图的路由
    heading: { type: String, required: true },
    title: { type: String, default: "" }, // 章名本身（heading 是"第 N 章　章名"）：改名的输入框预填它
    rename: { type: Function, default: null }, // (新章名) => Promise；不给就没有改名入口（待写、写到一半、正在写的章）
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
    loadLines: { type: Function, default: null },
    loadSeeds: { type: Function, default: null },
    onMark: { type: Function, default: null },
    onUnmark: { type: Function, default: null },
    quote: { type: Object, required: true },
    novelId: { type: String, default: "" },
    chapterId: { type: String, default: "" }, // 已存的章才给：能看写这一章时发给模型的内容
    proposals: { type: String, default: "" }, // 这一章待确认东西的接口路径；写作中的章不给
    updateError: { type: String, default: "" }, // 写完后更新失败的原因（章页待确认条里显示，带重试）
    retryUpdate: { type: String, default: "" }, // 重试写完后更新的接口路径
    offEnd: { type: Object, default: null }, // 写完后检测发现这一章没有停在计划的章末：{note}；写作中的章不给
    broken: { type: Object, default: null }, // 写到一半停了：{words}
    busy: Boolean, // 另一次写章正在进行：接着写、重写都不能点
  },
  emits: ["jump", "continue", "rewrite", "editing", "marks"],
  setup: () => ({ L: LABELS.focus, R: REQUESTS, looking: ref(false), idea: ref(""), chapterTitleProblem }),
  template: `
    <div class="chapter">
      <header class="doc-head">
        <div class="doc-head__text">
          <router-link class="doc-head__kicker doc-head__back" :to="backTo">{{ kicker }}</router-link>
          <h1 v-if="rename" class="doc-head__title">
            <!-- :max 放宽到 100：输入框自己拦在 30 会让"最多 30 个字"的提示永远出不来（粘贴的长文被默默截掉） -->
            <InlineName :value="title" label="章名" placeholder="章名" :max="100" :save="rename" :validate="chapterTitleProblem"><span class="inline-name__text" :title="heading">{{ heading }}</span></InlineName>
          </h1>
          <h1 v-else class="doc-head__title" :title="heading">{{ heading }}</h1>
        </div>
        <button v-if="chapterId" type="button" class="soft-btn" @click="looking = true">{{ R.look }}</button>
        <span class="status" :class="'status--' + status.kind">{{ status.text }}</span>
      </header>
      <RequestView v-if="looking" :novel-id="novelId" :chapter="chapterId" @close="looking = false" />

      <BasisBar :items="basis" :target="target" @jump="$emit('jump', $event)" />

      <div v-if="offEnd" class="off-end" role="status">
        <span class="off-end__title">{{ L.offEndBanner }}</span>
        <span v-if="offEnd.note" class="off-end__note">{{ offEnd.note }}</span>
      </div>

      <PrepareSteps v-if="steps" :steps="steps.list" :index="steps.index" />
      <ChapterBody v-else :paragraphs="paragraphs" :paper="paper" :live="live" :editable="editable" :raw="raw" :save="save" :marks="marks" :stale-marks="staleMarks" :on-range="onRange" :go-line="goLine" :load-lines="loadLines" :load-seeds="loadSeeds" :on-mark="onMark" :on-unmark="onUnmark" :quote="quote" @editing="$emit('editing', $event)" />

      <ChapterPending v-if="proposals && !steps" :novel-id="novelId" :url="proposals" :off-end="!!offEnd" :update-error="updateError" :retry-url="retryUpdate" @changed="$emit('marks')" />

      <div v-if="broken" class="broken">
        <div class="broken__text">
          <span class="broken__title">写到一半停了</span>
          <span class="broken__sub">已经写出的 {{ broken.words }} 字都保存着，没有丢。</span>
        </div>
        <span class="broken__actions">
          <IdeaFold v-model="idea" />
          <button type="button" class="soft-btn soft-btn--bold" :disabled="busy" @click="$emit('rewrite', idea.trim())">重新写这一章</button>
          <button type="button" class="btn" :disabled="busy" @click="$emit('continue', idea.trim())">从这里接着写</button>
        </span>
      </div>
    </div>`,
};
