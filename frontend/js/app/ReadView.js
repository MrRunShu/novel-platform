import { computed } from "vue";
import { apiUrl } from "../api.js";
import { use } from "../book/resource.js";
import ReadPage from "../readpage/ReadPage.js";
import { useBook } from "./bookContext.js";
import { usePref } from "./prefs.js";
import { undoChange } from "./undo.js";

const named = (items, column) => items.filter((i) => i.column === column).map(({ id, called, name }) => ({ id, name: called || name }));

export default {
  components: { ReadPage },
  setup() {
    const { book, goTo, title, nameOf, seek } = useBook();
    const source = use(() => book.toc);
    const called = (n) => (n.type === "volume" ? { ...n, cards: n.cards.map(called) } : { ...n, label: nameOf(n.id) });
    const toc = computed(() => source.value.data?.map(called));
    const chapters = computed(() => (toc.value || []).flatMap((n) => (n.type === "volume" ? n.cards : [n])).flatMap((c) => c.chapters));
    // 记着翻到哪，总览上写「读到第几章」
    const place = computed({
      get: () => book.readAt.value.key,
      set: (key) => (book.readAt.value = { key, no: chapters.value.find((c) => c.id === key)?.no || 0 }),
    });
    const textOf = async (id) => (await book.get(`/chapters/${id}`)).body;
    async function loadPeople(chapterId) {
      const [text] = await Promise.all([textOf(chapterId), book.world.load()]);
      if (!book.world.data) throw new Error(book.world.error);
      return book.world.data.people.map((p) => ({ id: p.id, name: p.name, in_chapter: text.includes(p.name), abilities: named(p.items, "ability"), resources: named(p.items, "resource") }));
    }
    async function exportBook() {
      const reply = await fetch(apiUrl(`/novels/${book.id}/book.txt`));
      if (!reply.ok) throw new Error("导出失败，请重试。");
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await reply.blob());
      link.download = `${title.value || "未命名"}.txt`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
    }
    return {
      source, toc, place, textOf, loadPeople, exportBook, goTo, title, size: usePref("read-size", 1), night: usePref("read-night", false),
      record: (body) => book.change("POST", "/world/changes", body, { quiet: true }), undo: (changeId) => undoChange(book, changeId), rev: book.rev,
      quote: computed(() => (seek.value?.id === place.value ? seek.value.quote : "")), sought: () => (seek.value = null),
    };
  },
  template: `
    <ReadPage v-model:place="place" v-model:size="size" v-model:night="night" :book-name="title" :toc="toc || []" :loading="!toc" :error="toc ? '' : source.error"
              :load-chapter="textOf" :export-book="exportBook" :load-people="loadPeople" :record-change="record" :undo-change="undo" :rev="rev" :quote="quote" @sought="sought" @go="goTo" @retry="source.load" />`,
};
