import { onMounted, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { BrokenBook, EditInPlace, Glyph, refOf, useDismiss, whenText } from "../ui/index.js";
import { SHELF, whereText } from "./labels.js";

// 书架上的一本：big 大行（书少时）｜row 小行｜tile 卡片。改名原地变文字框；⋯ 悬停或键盘走到才出，点了原地出「改名」「删除」。
// 打不开的书三种样子里都占一整行，写明原因，只能打开文件夹。
export default {
  components: { BrokenBook, EditInPlace, Glyph },
  props: {
    book: { type: Object, required: true },
    name: { type: String, required: true }, // 显示的名字（没起名的带日期）
    look: { type: String, required: true },
    flash: Boolean,
    rename: { type: Function, required: true },
  },
  emits: ["open", "remove", "open-folder"],
  setup(props) {
    const root = ref(null);
    const menu = ref(false);
    useDismiss(root, () => menu.value, () => (menu.value = false));
    onMounted(() => props.flash && root.value.scrollIntoView({ block: "nearest" }));
    return { root, menu, refOf, whereText, whenText, COMMON, SHELF };
  },
  template: `
    <div ref="root" class="sp-book" :class="['sp-book--' + look, { 'sp-book--flash': flash, 'sp-book--broken': book.broken, 'sp-book--menu': menu }]">
      <BrokenBook v-if="book.broken" class="sp-broken" :name="book.name || name" :reason="book.broken.reason">
        <button type="button" class="ui-lk ui-lk--s" @click="$emit('open-folder')">{{ COMMON.openFolder }}</button></BrokenBook>
      <EditInPlace v-else class="sp-rename" :keep="refOf('book', book.id) + '/name'" :value="book.name || ''" :label="COMMON.bookName" :placeholder="COMMON.unnamed" :save="(text) => rename(book.id, text)" buttons work><template #view="{ edit }">
        <button type="button" class="sp-go" :title="name" @click="$emit('open')">
          <span class="sp-name" :class="{ 'sp-name--un': !book.name }">{{ name }}</span><span class="sp-where">{{ whereText(book) }}</span>
          <span class="sp-count"><template v-if="book.chapters"><b class="ui-num">{{ book.chapters }}</b><i>{{ SHELF.chapter }}</i></template><i v-else>{{ SHELF.unwritten }}</i></span>
          <span class="sp-when">{{ whenText(book.last_opened || book.created) }}</span>
        </button>
        <span class="sp-acts">
          <template v-if="menu">
            <button type="button" class="ui-lk ui-lk--s" @click="menu = false; edit()">{{ COMMON.rename }}</button>
            <button type="button" class="ui-lk ui-lk--s ui-lk--del" @click="menu = false; $emit('remove')">{{ COMMON.remove }}</button></template>
          <button type="button" class="sp-more" :aria-label="SHELF.more" :title="SHELF.more" :aria-expanded="menu" @click="menu = !menu"><Glyph name="more" /></button></span>
      </template></EditInPlace>
    </div>`,
};
