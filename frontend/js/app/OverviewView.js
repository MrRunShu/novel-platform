import { computed } from "vue";
import { use } from "../book/resource.js";
import { toOverview } from "../book/shapes.js";
import { create } from "../book/story.js";
import OverviewPage from "../overviewpage/OverviewPage.js";
import { useBook } from "./bookContext.js";
import { renameBook } from "./shelf.js";

export default {
  components: { OverviewPage },
  setup() {
    const { book, goTo, cards, cardView, flash, flashId } = useBook();
    const now = use(() => book.overview);
    const lines = use(() => book.lines);
    const overview = computed(() => now.value.data && lines.value.data && book.story.value && toOverview(now.value.data, book.story.value, lines.value.data));
    const error = computed(() => (overview.value ? "" : now.value.error || lines.value.error));
    const rename = async (title) => {
      await renameBook(book.id, title);
      await Promise.all([now.value.load(), book.meta.load()]);
    };
    const add = async (draft) => flash((await create(book, draft)).id);
    // 去第一张有待处理的卡，直接看到那一栏
    function inbox() {
      const { id } = cards.value.find((c) => c.waiting);
      const view = cardView(id);
      view.value = { ...view.value, chapterId: "", stageId: "", route: "off", filter: "all" };
      goTo("card:" + id);
    }
    const retry = () => (now.value.load(), lines.value.load());
    return { overview, error, rename, add, inbox, retry, goTo, flashId, readAt: book.readAt };
  },
  template: `<OverviewPage :overview="overview" :error="error" :read-chapter="readAt.no" :flash-id="flashId" :rename="rename" :create="add" @go="goTo" @inbox="inbox" @retry="retry" />`,
};
