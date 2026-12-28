import { computed, onMounted, ref, watch } from "vue";
import { api } from "../api.js";
import { use } from "../book/resource.js";
import { worldActions } from "../book/worldActions.js";
import { reasonOf } from "../ui/index.js";
import WorldPage from "../worldpage/WorldPage.js";
import { useBook } from "./bookContext.js";
import { PLACES } from "./labels.js";
import { say } from "./notice.js";
import { undoBlend } from "./undo.js";

const WISH_FOR = 10_000; // 毫秒

export default {
  components: { WorldPage },
  setup() {
    const { book, desk, goTo, wish, answerBack, shelf, templates, closable, closePage } = useBook();
    const page = ref(null);
    const source = use(() => book.world);
    const toc = use(() => book.toc);

    // 写给 AI 的意见存在浏览器里，配到各条设定、各个人物上
    const world = computed(() => {
      const now = source.value.data;
      const notesOf = Object.groupBy(desk.notes.value, (n) => n.link);
      const withNotes = (kind) => (x) => (notesOf[`${kind}:${x.id}`] ? { ...x, notes: notesOf[`${kind}:${x.id}`] } : x);
      return now && { ...now, entries: now.entries.map(withNotes("entry")), people: now.people.map(withNotes("person")) };
    });
    const nameOf = (target) => [...world.value.entries.map((e) => [`entry:${e.id}`, e.name]), ...world.value.people.map((p) => [`person:${p.id}`, p.name])].find(([ref]) => ref === target)?.[1];
    const base = worldActions(book, () => undoBlend(book));
    // 写下要求、否掉了 AI 写的，都在等 AI 接话。去掉的是不是 AI 写的，由后台认：不是的它不出声
    const after = (told, ...names) => Object.fromEntries(names.map((name) => [name, async (...what) => {
      const made = await base[name](...what);
      told();
      return made;
    }]));
    const actions = {
      ...base,
      ...after(answerBack.requirementsChanged, "addRequirement", "editRequirement", "removeRequirement"),
      ...after(answerBack.settingDropped, "saveEntry", "removeEntry", "savePerson", "removePerson", "removeRelation", "removeChange", "saveSystem", "removeSystem", "decide"),
      addNote: async (target, text) => desk.note({ kind: PLACES.world, where: nameOf(target), text, link: target }),
      // 预览一份模板，不进这本书
      loadTemplate: (id) => api("GET", `/templates/${id}`),
      async saveTemplate(body) {
        const made = await base.saveTemplate(body);
        await templates.load();
        return made;
      },
    };
    const chapters = computed(() => (toc.value.data || []).flatMap((n) => (n.type === "volume" ? n.cards : [n])).flatMap((c) => c.chapters).map((c) => ({ id: c.id, number: c.no, name: c.title })));
    const ready = computed(() => world.value && templates.data && toc.value.data);
    const error = computed(() => (ready.value ? "" : source.value.error || templates.error || toc.value.error));
    const retry = () => [source.value, toc.value, templates].forEach((r) => r.load());

    // 别处说要看哪一样：数据到了、页面在了就翻开。刚写出来的，问他的那张卡可能比世界观先到：没找到的，几秒里来了新的再试
    const fulfil = () => {
      const now = wish.value;
      if (!now || !ready.value || !page.value) return;
      now.until ||= Date.now() + WISH_FOR;
      if (page.value.open(now.ref) !== false || Date.now() > now.until) wish.value = null;
    };
    watch([wish, ready, world, page], fulfil, { flush: "post" });
    onMounted(fulfil);

    // 从零开始，就是右边那张选模板的卡上的「不用模板」
    const blank = () => {
      const card = desk.inbox.value.find((x) => x.type === "template");
      return card && desk.act(card, { key: "no" }).catch((e) => say(reasonOf(e)));
    };
    const quote = ({ ref, head, name }) => desk.quote(ref.split("/")[0], name, `${head}：${name}`);
    return { world, ready, error, retry, chapters, page, shelf, actions, goTo, blank, quote, fill: desk.fill, closable, closePage };
  },
  template: `
    <WorldPage ref="page" :world="ready ? world : null" :error="error" :chapters="chapters" :shelf="shelf" :actions="actions" :closable="closable"
               @go="goTo" @close="closePage" @retry="retry" @blank="blank" @quote="quote" @say="fill" />`,
};
