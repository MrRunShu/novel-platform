import { computed } from "vue";
import { homeOf, isTip } from "../book/inbox.js";
import { use } from "../book/resource.js";
import { toOverview } from "../book/shapes.js";
import { create } from "../book/story.js";
import OverviewPage from "../overviewpage/OverviewPage.js";
import { reasonOf } from "../ui/index.js";
import { useBook } from "./bookContext.js";
import { say } from "./notice.js";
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
    async function add(draft) {
      const { id } = await create(book, draft);
      flash(id);
      if (draft.kind !== "card") return;
      await goTo(`card:${id}`);
      desk.leadOn(id);
    }
    // 按钮上写着「定阶段卡」：不光过去，还要真的开始定。和聊天栏的「去做」是同一件事
    let going = false; // 连点两下只算一次
    async function doNext() {
      if (going) return;
      going = true;
      await desk.proceed("").catch((e) => say(reasonOf(e)));
      going = false;
    }
    // 去第一件待处理所在的页；是故事卡就直接看到那一栏
    const inbox = () => goTo(homeOf(desk.inbox.value.find((x) => !isTip(x))).replace(/^card:/, "inbox:"));
    return { overview, error, rename, add, inbox, doNext, retry: () => now.value.load(), goTo, flashId, readAt: book.readAt };
  },
  template: `<OverviewPage :overview="overview" :error="error" :read-chapter="readAt.no" :flash-id="flashId" :rename="rename" :create="add" @next="doNext" @go="goTo" @inbox="inbox" @retry="retry" />`,
};
