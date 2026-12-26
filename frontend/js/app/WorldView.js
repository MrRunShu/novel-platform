import { computed, onMounted, ref, watch } from "vue";
import { api } from "../api.js";
import { answerOpening, handOverCard, startFromScratch, toOpeningCards } from "../book/openingInbox.js";
import { resource, use } from "../book/resource.js";
import { worldActions } from "../book/worldActions.js";
import { reasonOf } from "../ui/index.js";
import WorldPage from "../worldpage/WorldPage.js";
import { useShelf } from "../worldtemplates/useShelf.js";
import { useBook } from "./bookContext.js";
import { DESK } from "./labels.js";
import { say } from "./notice.js";
import { undoBlend } from "./undo.js";
import WithDesk from "./WithDesk.js";

// 模板库全软件一份；自己另存过模板以后要重取
const templates = resource(() => api("GET", "/templates"));

// 世界观页。右边是新开书停下来问的那几张卡，答完自己收走。
export default {
  components: { WithDesk, WorldPage },
  setup() {
    const { book, goTo, wish } = useBook();
    const page = ref(null);
    const world = use(() => book.world);
    const toc = use(() => book.toc);
    const opening = use(() => book.opening);
    use(() => templates);
    const shelf = useShelf(() => templates.data || { groups: [], templates: [] });
    shelf.open();

    const base = worldActions(book, () => undoBlend(book));
    const actions = {
      ...base,
      // 预览一份模板，不进这本书
      loadTemplate: (id) => api("GET", `/templates/${id}`),
      async saveTemplate(body) {
        const made = await base.saveTemplate(body);
        await templates.load();
        return made;
      },
    };
    const chapters = computed(() => (toc.value.data || []).flatMap((n) => (n.type === "volume" ? n.cards : [n])).flatMap((c) => c.chapters).map((c) => ({ id: c.id, number: c.no, name: c.title })));
    const ready = computed(() => world.value.data && templates.data && toc.value.data);
    const error = computed(() => (ready.value ? "" : world.value.error || templates.error || toc.value.error));
    const retry = () => [world.value, toc.value, templates].forEach((r) => r.load());

    // 别处说要看哪一样：数据到了、页面在了就翻开
    const fulfil = () => {
      if (!wish.value || !ready.value || !page.value) return;
      page.value.open(wish.value.ref);
      wish.value = null;
    };
    watch([wish, ready, page], fulfil, { flush: "post" });
    onMounted(fulfil);

    // ---- 新开书 ----
    const handOver = ref(false); // 他连着两格都说随便：问一次后面要不要都交给 AI
    const cards = computed(() => [...(handOver.value ? [handOverCard] : []), ...toOpeningCards(opening.value.data)]);
    async function answer(card, reply) {
      const now = await answerOpening(book, card, reply);
      handOver.value = !!now?.hand_over;
    }
    const busy = computed(() => (opening.value.data?.state === "running" ? { text: DESK.phase(opening.value.data.phase) } : null));
    const stop = () => book.change("POST", "/opening/stop");
    const blank = () => startFromScratch(book).catch((e) => say(reasonOf(e)));
    return { world, ready, error, retry, chapters, page, shelf, actions, goTo, cards, answer, busy, stop, blank };
  },
  template: `
    <WithDesk :cards="cards" :act="answer" :busy="busy" :stop="stop" :go="goTo" :shelf="shelf">
      <WorldPage ref="page" :world="ready ? world.data : null" :error="error" :chapters="chapters" :shelf="shelf" :actions="actions" @go="goTo" @retry="retry" @blank="blank" />
    </WithDesk>`,
};
