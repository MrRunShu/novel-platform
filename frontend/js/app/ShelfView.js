import { computed, inject } from "vue";
import { useRouter } from "vue-router";
import { use } from "../book/resource.js";
import ShelfNav from "../shell/ShelfNav.js";
import ShelfPage from "../shelfpage/ShelfPage.js";
import { usePref } from "./prefs.js";
import { defaultModel } from "./settings.js";
import { bookRows, books, openFolder, removeBook, renameBook } from "./shelf.js";

export default {
  components: { ShelfNav, ShelfPage },
  setup() {
    const router = useRouter();
    use(() => books);
    const collapsed = usePref("side-collapsed", false);
    const prefs = usePref("shelf", { sort: "opened", view: "list" });
    const open = (id) => router.push(`/n/${id}`);
    return { books, rows: computed(() => bookRows(books.data)), collapsed, prefs, open, defaultModel, openFolder, removeBook, renameBook, newBook: inject("newBook"), openSettings: inject("openSettings") };
  },
  template: `
    <div class="app ui-root ui-on-paper">
      <ShelfNav v-model:collapsed="collapsed" :books="rows" :default-model="defaultModel()" @book="open" @new-book="newBook" @settings="openSettings" />
      <ShelfPage v-model:prefs="prefs" :books="books.data || []" :loading="!books.data" :error="books.data ? '' : books.error" :rename="renameBook" :remove="removeBook"
                 @open="open" @new-book="newBook" @open-folder="openFolder" @retry="books.load" />
    </div>`,
};
