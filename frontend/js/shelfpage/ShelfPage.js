import { computed, reactive, ref } from "vue";
import { COMMON, REMOVE, optionsOf } from "../labels/base.js";
import { ConfirmDialog, SearchBox, Segmented, StateBlock, whenText } from "../ui/index.js";
import BookItem from "./BookItem.js";
import { MANY, SORTS, latestBook, shownBooks } from "./books.js";
import { SHELF, bookName, whereText } from "./labels.js";

// 书架的主区：刊头、「接着写」头条、全部的书。不含侧栏（ShelfNav）和「新建小说」的框（那个框每一页都要用，放在外壳里，这里只发 new-book）。
// prefs（v-model）：{ sort, view }，由外面存。改名、删除返回 Promise，抛错就把原因写在旁边。
export default {
  components: { BookItem, ConfirmDialog, SearchBox, Segmented, StateBlock },
  props: {
    books: { type: Array, default: () => [] }, // 见 books.js
    prefs: { type: Object, default: () => ({ sort: "opened", view: "list" }) },
    flashId: { type: String, default: "" },
    loading: Boolean,
    error: { type: String, default: "" },
    rename: { type: Function, required: true }, // (id, 新名字) => Promise
    remove: { type: Function, required: true }, // (id) => Promise
  },
  emits: ["update:prefs", "open", "new-book", "open-folder", "retry"],
  setup(props, { emit }) {
    const search = reactive({ query: "", filter: "all" });
    const removing = ref(null);
    const many = computed(() => props.books.length > MANY);
    const latest = computed(() => latestBook(props.books));
    // 书少时没有那排工具，藏着的筛选不能还在起作用
    const shown = computed(() => (many.value ? shownBooks(props.books, { ...search, sort: props.prefs.sort }) : shownBooks(props.books)));
    const grid = computed(() => many.value && props.prefs.view === "grid");
    const set = (patch) => emit("update:prefs", { ...props.prefs, ...patch });
    const nextSort = () => set({ sort: SORTS[(SORTS.indexOf(props.prefs.sort) + 1) % SORTS.length] });
    return { search, removing, many, latest, shown, grid, set, nextSort, bookName, whereText, whenText, FILTERS: optionsOf(SHELF.filters), VIEWS: optionsOf(SHELF.views), COMMON, REMOVE, SHELF };
  },
  template: `
    <main class="sp">
      <div class="sp-wrap">
        <header class="sp-mast"><h1 class="ui-kick sp-kick">{{ SHELF.title }}</h1><span v-if="!loading && !error" class="ui-pm">{{ SHELF.total(books.length) }}</span><span class="ui-sp"></span>
          <button v-if="books.length" type="button" class="ui-lk sp-mast__add" @click="$emit('new-book')">{{ SHELF.add }}</button></header>
        <StateBlock v-if="error" kind="error" class="sp-state" :text="error" @retry="$emit('retry')" />
        <StateBlock v-else-if="loading" kind="loading" class="sp-state" />
        <div v-else-if="!books.length" class="sp-empty"><button type="button" class="sp-hero sp-hero--new" @click="$emit('new-book')">{{ SHELF.add }}</button></div>
        <template v-else>
          <section v-if="latest" class="sp-lead" :aria-label="SHELF.lead">
            <div class="sp-lead__text"><span class="ui-kick sp-kick">{{ SHELF.lead }}</span>
              <button type="button" class="sp-hero" :class="{ 'sp-hero--un': !latest.name }" :title="bookName(latest, books)" @click="$emit('open', latest.id)">{{ bookName(latest, books) }}</button>
              <span class="sp-lead__where">{{ latest.where ? SHELF.at(whereText(latest, true)) : whereText(latest) }}{{ latest.last_opened ? '，' + whenText(latest.last_opened, { detail: true }) : '' }}</span></div>
            <button type="button" class="ui-b1" @click="$emit('open', latest.id)">{{ SHELF.resume }}<span class="sp-lead__go" aria-hidden="true">›</span></button>
          </section>
          <div class="sp-zone" :class="{ 'sp-zone--first': !latest }" data-scroll="list">
            <div v-if="many" class="sp-tools">
              <SearchBox v-model="search.query" :label="SHELF.search" />
              <Segmented v-model="search.filter" :options="FILTERS" :label="SHELF.filter" /><span class="ui-sp"></span>
              <button type="button" class="ui-lk ui-lk--gray" :title="SHELF.sort" @click="nextSort">{{ SHELF.sorts[prefs.sort] }}</button>
              <Segmented :model-value="prefs.view" :options="VIEWS" :label="SHELF.view" @update:model-value="set({ view: $event })" />
            </div>
            <div v-if="!grid && shown.length" class="sp-head" aria-hidden="true"><span>{{ SHELF.columns.name }}</span><span>{{ SHELF.columns.progress }}</span>
              <span class="sp-head__right">{{ SHELF.columns.chapters }}</span><span>{{ SHELF.columns.opened }}</span></div>
            <div :class="{ 'sp-grid': grid }">
              <BookItem v-for="b in shown" :key="b.id" :book="b" :name="bookName(b, books)" :look="grid ? 'tile' : many ? 'row' : 'big'" :flash="b.id === flashId" :rename="rename"
                        @open="$emit('open', b.id)" @remove="removing = b" @open-folder="$emit('open-folder', b.id)" />
            </div>
            <div v-if="!shown.length" class="sp-nohit"><span>{{ COMMON.noMatch }}</span>
              <button type="button" class="ui-lk" @click="search.query = ''; search.filter = 'all'">{{ SHELF.clear }}</button></div>
          </div>
        </template>
      </div>
      <ConfirmDialog v-if="removing" :title="SHELF.removeTitle(bookName(removing, books))" :gone="SHELF.removeGone(removing.chapters)" :note="REMOVE.final" :action="REMOVE.action.book"
                     :work="() => remove(removing.id)" @done="removing = null" @cancel="removing = null" />
    </main>`,
};
