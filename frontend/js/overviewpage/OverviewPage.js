import { COMMON } from "../labels/base.js";
import { EditInPlace, Glyph, StateBlock, whenText } from "../ui/index.js";
import SideColumn from "./SideColumn.js";
import StoryIndex from "./StoryIndex.js";
import { OVER } from "./labels.js";

// 总览的主区：书名、下一步、待处理、故事目录、右边一栏（世界观、故事线、正文、token 用量）。不含侧栏。
// overview：{ title, written_chapters, words, waiting,
//   next: { title, full 卡名没截短的, button, sub, at（sub 后面带的时间，可空）, target（引用）},
//   tree: 和侧栏同一棵树，每个节点多 chapters、planned_chapters、is_current,
//   world: { count, pending, last_changed }, lines: { count, open, recent: [{ id, name, color, chapter_no }] }, usage: { today, total, by_task } }
// readChapter：读到第几章（存在浏览器里，由外面取）；0 = 没读过。
export default {
  components: { EditInPlace, Glyph, SideColumn, StateBlock, StoryIndex },
  props: {
    overview: { type: Object, default: null },
    readChapter: { type: Number, default: 0 },
    flashId: { type: String, default: "" },
    error: { type: String, default: "" },
    rename: { type: Function, required: true }, // (新书名) => Promise
    create: { type: Function, required: true }, // ({ kind: "card"｜"volume", premise, name }) => Promise
  },
  emits: ["next", "go", "inbox", "retry"], // next 是点了「下一步」的按钮：真的开始做； go 带引用：card:id｜volume:id｜page:world｜page:lines｜page:read，和「下一步」的 target
  setup: () => ({ whenText, COMMON, OVER }),
  template: `
    <main class="op">
      <div v-if="error || !overview" class="op-wrap">
        <StateBlock v-if="error" kind="error" :text="error" @retry="$emit('retry')" /><StateBlock v-else kind="loading" class="op-loading" /></div>
      <div v-else class="op-wrap">
        <header class="op-mast">
          <div class="op-mast__top"><span class="ui-kick op-kick">{{ OVER.title }}</span><span class="ui-sp"></span>
            <span v-if="overview.written_chapters" class="ui-pm">{{ OVER.written(overview.written_chapters, overview.words) }}</span></div>
          <div class="op-mast__name">
            <EditInPlace class="op-rename" keep="page:overview/title" :value="overview.title" :label="COMMON.bookName" :placeholder="COMMON.unnamed" :save="rename" buttons work><template #view="{ edit }">
              <h1 class="op-title ui-one" :class="{ 'op-title--un': !overview.title }" :title="overview.title" @dblclick="edit">{{ overview.title || COMMON.unnamed }}</h1>
              <button type="button" class="ui-icon" :aria-label="COMMON.rename" :title="COMMON.rename" @click="edit"><Glyph name="edit" :size="16" /></button></template></EditInPlace>
          </div>
        </header>
        <section class="op-lead">
          <div class="op-next"><span class="ui-kick op-kick">{{ COMMON.nextStep }}</span>
            <button type="button" class="op-next__title" :title="overview.next.full" @click="$emit('go', overview.next.target)">{{ overview.next.title }}</button>
            <div class="op-next__row"><button type="button" class="ui-b1" @click="$emit('next')">{{ overview.next.button }}<span class="op-next__go" aria-hidden="true">›</span></button>
              <span v-if="overview.next.sub" class="op-next__sub" :title="overview.next.sub">{{ overview.next.sub }}{{ overview.next.at ? '，' + whenText(overview.next.at, { detail: true }) : '' }}</span></div></div>
          <div class="op-wait"><button v-if="overview.waiting" type="button" class="op-wait__box" @click="$emit('inbox')"><span class="ui-kick op-kick">{{ OVER.waiting }}</span>
            <span class="op-big"><b class="ui-num op-wait__n">{{ overview.waiting }}</b><span>{{ OVER.waitingUnit }}</span><span class="ui-sp"></span><span class="op-wait__see">{{ COMMON.see }}</span></span></button></div>
        </section>
        <div class="op-body">
          <StoryIndex :tree="overview.tree" :flash-id="flashId" :create="create" @go="$emit('go', $event)" />
          <SideColumn :overview="overview" :read-chapter="readChapter" @go="$emit('go', $event)" />
        </div>
      </div>
    </main>`,
};
