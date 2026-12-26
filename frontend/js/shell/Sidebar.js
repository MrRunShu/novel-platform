import { computed, ref } from "vue";
import { COMMON, NAV } from "../labels/base.js";
import { Glyph, useDismiss } from "../ui/index.js";
import StoryTree from "./StoryTree.js";
import { bookCover, bookInitial } from "./bookCover.js";

const PAGES_TOP = ["overview", "world"];
const PAGES_BOTTOM = ["lines", "read"];

// 侧栏（除书架外各页同一份）。展开 244 宽、收起 60 宽，收起时同样这几样只剩图标。
// 只管长相和交互：数据全从外面传入，点了什么往外抛，自己不取数、不跳页。
// 要去的地方都是 go 事件，带一个引用：page:overview、card:c1、volume:v1。
export default {
  components: { Glyph, StoryTree },
  props: {
    book: { type: Object, required: true }, // { id, name, cover }
    books: { type: Array, default: () => [] }, // 换书单子：[{ id, name, sub, cover }]
    tree: { type: Array, required: true }, // 见 StoryTree
    page: { type: String, default: "" }, // 亮哪一页：overview | world | lines | read；在故事卡或卷纲页时留空，用 currentId
    currentId: { type: String, default: "" },
    defaultModel: { type: String, default: "" }, // 设置下面那行小字；空就写「未连接」
    collapsed: Boolean,
    draft: { type: Object, default: null },
    flashId: { type: String, default: "" },
    rename: { type: Function, default: null }, // (引用, 新名字) => Promise：存上了才收起输入框，抛错就把原因写在输入框下面
  },
  emits: ["update:collapsed", "go", "shelf", "remove", "add", "book", "new-book", "settings"],
  setup(props, { emit }) {
    const root = ref(null);
    const popup = ref(""); // books | story
    useDismiss(root, () => !!popup.value, () => (popup.value = ""));
    const toggle = (name) => (popup.value = popup.value === name ? "" : name);
    const all = computed(() => props.tree.flatMap((n) => [n, ...(n.children || [])]));
    const waiting = computed(() => all.value.reduce((n, node) => n + (node.waiting || 0), 0));
    const running = computed(() => all.value.some((n) => n.running));
    const inStory = computed(() => all.value.some((n) => n.id === props.currentId));
    const pick = (event, payload) => {
      popup.value = "";
      emit(event, payload);
    };
    return { root, popup, toggle, waiting, running, inStory, pick, bookCover, bookInitial, COMMON, NAV, PAGES_TOP, PAGES_BOTTOM };
  },
  template: `
    <nav ref="root" class="side-nav" :class="{ 'side-nav--min': collapsed }" :aria-label="NAV.label">
      <template v-if="!collapsed">
        <div class="side-top">
          <button type="button" class="side-shelf" @click="$emit('shelf')"><Glyph name="shelf" />{{ NAV.shelf }}</button>
          <button type="button" class="side-fold" :aria-label="NAV.collapse" :title="NAV.collapse" @click="$emit('update:collapsed', true)"><Glyph name="left" /></button>
        </div>
        <button type="button" class="side-book" :class="{ 'side-book--on': popup === 'books', 'side-book--un': !book.name }" :title="NAV.switchBook"
                :aria-expanded="popup === 'books'" @click="toggle('books')">
          <span class="side-spine" :style="{ background: bookCover(book) }" aria-hidden="true">{{ bookInitial(book) }}</span>
          <span class="side-book__name">{{ book.name || COMMON.unnamed }}</span><Glyph name="down" class="side-chev" />
        </button>
        <div class="side-hr"></div>
        <button v-for="p in PAGES_TOP" :key="p" type="button" class="side-pg" :class="{ 'side-pg--on': page === p }" :aria-current="page === p ? 'page' : null"
                @click="$emit('go', 'page:' + p)"><Glyph :name="p" />{{ NAV.pages[p] }}</button>
        <StoryTree :tree="tree" :current-id="currentId" :draft="draft" :flash-id="flashId" :rename="rename"
                   @go="$emit('go', $event)" @remove="$emit('remove', $event)" @add="$emit('add', $event)" />
        <button v-for="p in PAGES_BOTTOM" :key="p" type="button" :data-needs="p === 'lines' ? p : null" class="side-pg" :class="{ 'side-pg--on': page === p }" :aria-current="page === p ? 'page' : null"
                @click="$emit('go', 'page:' + p)"><Glyph :name="p" />{{ NAV.pages[p] }}</button>
        <span class="side-gap"></span>
        <div class="side-hr"></div>
        <button type="button" class="side-ai" @click="$emit('settings')"><Glyph name="settings" />
          <span class="side-ai__text"><span class="side-ai__title">{{ NAV.settings }}</span><span class="side-ai__model ui-one">{{ defaultModel || NAV.noModel }}</span></span>
        </button>
      </template>
      <template v-else>
        <button type="button" class="side-fold" :aria-label="NAV.expand" :title="NAV.expand" @click="$emit('update:collapsed', false)"><Glyph name="right" /></button>
        <button type="button" class="side-ic" :aria-label="NAV.shelf" :title="NAV.shelf" @click="$emit('shelf')"><Glyph name="shelf" /></button>
        <button type="button" class="side-ic" :class="{ 'side-ic--on': popup === 'books' }" :aria-label="NAV.switchBook" :title="book.name || NAV.switchBook"
                :aria-expanded="popup === 'books'" @click="toggle('books')">
          <span class="side-spine" :style="{ background: bookCover(book) }">{{ bookInitial(book) }}</span></button>
        <div class="side-hr"></div>
        <button v-for="p in PAGES_TOP" :key="p" type="button" class="side-ic" :class="{ 'side-ic--on': page === p }" :aria-label="NAV.pages[p]" :title="NAV.pages[p]"
                :aria-current="page === p ? 'page' : null" @click="$emit('go', 'page:' + p)"><Glyph :name="p" /></button>
        <button type="button" class="side-ic" :class="{ 'side-ic--on': popup === 'story' || inStory }" :aria-label="NAV.story"
                :title="waiting ? NAV.story + ' · ' + NAV.waiting(waiting) : NAV.story" :aria-expanded="popup === 'story'" @click="toggle('story')">
          <Glyph name="story" /><i v-if="running" class="side-ic__dot" aria-hidden="true"></i><i v-else-if="waiting" class="side-ic__n ui-num">{{ waiting }}</i></button>
        <button v-for="p in PAGES_BOTTOM" :key="p" type="button" :data-needs="p === 'lines' ? p : null" class="side-ic" :class="{ 'side-ic--on': page === p }" :aria-label="NAV.pages[p]" :title="NAV.pages[p]"
                :aria-current="page === p ? 'page' : null" @click="$emit('go', 'page:' + p)"><Glyph :name="p" /></button>
        <span class="side-gap"></span>
        <button type="button" class="side-ic" :aria-label="NAV.settings" :title="NAV.settings + ' · ' + (defaultModel || NAV.noModel)" @click="$emit('settings')"><Glyph name="settings" /></button>
      </template>

      <div v-if="popup === 'books'" class="ui-pop side-pop side-pop--books" role="dialog" :aria-label="NAV.switchBook">
        <span class="ui-pop__hint">{{ NAV.switchBook }}</span>
        <div class="side-books" data-scroll="list">
          <button v-for="b in books" :key="b.id" type="button" class="ui-row side-bk" :class="{ 'ui-row--on': b.id === book.id }" @click="pick('book', b.id)">
            <span class="side-spine" :style="{ background: bookCover(b) }" aria-hidden="true">{{ bookInitial(b) }}</span>
            <span class="side-bk__text"><span class="side-bk__name ui-one">{{ b.name || COMMON.unnamed }}</span>
              <span v-if="b.id === book.id || b.sub" class="side-bk__sub ui-one">{{ b.id === book.id ? NAV.currentBook : b.sub }}</span></span>
          </button>
        </div>
        <div class="ui-hr"></div>
        <button type="button" class="ui-row ui-row--act" @click="pick('new-book')">{{ NAV.newBook }}</button>
      </div>
      <div v-if="popup === 'story'" class="ui-pop side-pop side-pop--story" role="dialog" :aria-label="NAV.story">
        <StoryTree :tree="tree" :current-id="currentId" :draft="draft" :flash-id="flashId" :rename="rename"
                   @go="pick('go', $event)" @remove="pick('remove', $event)" @add="pick('add', $event)" />
      </div>
    </nav>`,
};
