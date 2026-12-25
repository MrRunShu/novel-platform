import { COMMON, NAV } from "../labels/base.js";
import { Glyph } from "../ui/index.js";
import { bookCover, bookInitial } from "./bookCover.js";

// 书架页的侧栏：只有「书架」（亮着）、全部的书、＋ 新建小说、设置。书的列表自己滚。
export default {
  components: { Glyph },
  props: {
    books: { type: Array, required: true }, // [{ id, name, sub, cover }]
    defaultModel: { type: String, default: "" },
    collapsed: Boolean,
  },
  emits: ["update:collapsed", "book", "new-book", "settings"],
  setup: () => ({ COMMON, NAV, bookCover, bookInitial }),
  template: `
    <nav class="side-nav" :class="{ 'side-nav--min': collapsed }" :aria-label="NAV.label">
      <template v-if="!collapsed">
        <div class="side-top">
          <span class="side-shelf side-shelf--on" aria-current="page"><Glyph name="shelf" />{{ NAV.shelf }}</span>
          <button type="button" class="side-fold" :aria-label="NAV.collapse" :title="NAV.collapse" @click="$emit('update:collapsed', true)"><Glyph name="left" /></button>
        </div>
        <div class="side-hr"></div>
        <span class="ui-pop__hint">{{ NAV.allBooks }}</span>
        <div class="side-books" data-scroll="list">
          <button v-for="b in books" :key="b.id" type="button" class="ui-row side-bk" @click="$emit('book', b.id)">
            <span class="side-spine" :style="{ background: bookCover(b) }" aria-hidden="true">{{ bookInitial(b) }}</span>
            <span class="side-bk__text"><span class="side-bk__name ui-one">{{ b.name || COMMON.unnamed }}</span><span v-if="b.sub" class="side-bk__sub ui-one">{{ b.sub }}</span></span>
          </button>
        </div>
        <button type="button" class="ui-row ui-row--act" @click="$emit('new-book')">{{ NAV.newBook }}</button>
        <div class="side-hr"></div>
        <button type="button" class="side-ai" @click="$emit('settings')"><Glyph name="settings" />
          <span class="side-ai__text"><span class="side-ai__title">{{ NAV.settings }}</span><span class="side-ai__model ui-one">{{ defaultModel || NAV.noModel }}</span></span>
        </button>
      </template>
      <template v-else>
        <button type="button" class="side-fold" :aria-label="NAV.expand" :title="NAV.expand" @click="$emit('update:collapsed', false)"><Glyph name="right" /></button>
        <span class="side-ic side-ic--on" role="img" :aria-label="NAV.shelf"><Glyph name="shelf" /></span>
        <span class="side-gap"></span>
        <button type="button" class="side-ic" :aria-label="NAV.newBook" :title="NAV.newBook" @click="$emit('new-book')">＋</button>
        <button type="button" class="side-ic" :aria-label="NAV.settings" :title="NAV.settings + ' · ' + (defaultModel || NAV.noModel)" @click="$emit('settings')"><Glyph name="settings" /></button>
      </template>
    </nav>`,
};
