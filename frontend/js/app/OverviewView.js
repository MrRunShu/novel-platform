import { computed } from "vue";
import { homeOf, isTip } from "../book/inbox.js";
import { use } from "../book/resource.js";
import { toOverview } from "../book/shapes.js";
import { create } from "../book/story.js";
import OverviewPage from "../overviewpage/OverviewPage.js";
import { useBook } from "./bookContext.js";
import { renameBook } from "./shelf.js";

export default {
  components: { OverviewPage },
  setup() {
    const { book, desk, goTo, flash, flashId } = useBook();
    const now = use(() => book.overview);
    const overview = computed(() => now.value.data && book.story.value && toOverview(now.value.data, book.story.value, desk.inbox.value));
    const error = computed(() => (overview.value ? "" : now.value.error));
    const rename = async (title) => {
      await renameBook(book.id, title);
      await Promise.all([now.value.load(), book.meta.load()]);
    };
    const add = async (draft) => flash((await create(book, draft)).id);
    // 去第一件待处理所在的页；是故事卡就直接看到那一栏
    const inbox = () => goTo(homeOf(desk.inbox.value.find((x) => !isTip(x))).replace(/^card:/, "inbox:"));
    return { overview, error, rename, add, inbox, retry: () => now.value.load(), goTo, flashId, readAt: book.readAt };
  },
  template: `<OverviewPage :overview="overview" :error="error" :read-chapter="readAt.no" :flash-id="flashId" :rename="rename" :create="add" @go="goTo" @inbox="inbox" @retry="retry" />`,
};
