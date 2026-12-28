import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { SKILLS } from "../labels/skills.js";
import { Glyph, StateBlock, reasonOf } from "../ui/index.js";
import { choices, named } from "./model.js";
import BookSkills from "./BookSkills.js";
import SkillAdd from "./SkillAdd.js";
import SkillForm from "./SkillForm.js";
import SkillList from "./SkillList.js";
import SkillPreview from "./SkillPreview.js";
import SkillView from "./SkillView.js";

const SEARCH_FROM = 9; // 有这么多个才出现搜索
const SAID_MS = 2200;
const FRESH_MS = 1700; // 刚装上的那一行亮这么久

// 设置里的「Skill」这一页，自己带标题行。一个都没装时，打开就是添加那一屏。
// 这里管现在是哪一屏、怎么退回去；每一屏自己画、自己等结果。左上角返回和 Esc 是同一件事。
export default {
  components: { BookSkills, Glyph, SkillAdd, SkillForm, SkillList, SkillPreview, SkillView, StateBlock },
  props: {
    shelf: { type: Object, required: true }, // app/skills.js 的 skills：{ data, error, load }
    actions: { type: Object, required: true }, // app/skills.js 的 skillActions
    inBook: { type: Object, default: null }, // 开着的这本书在用的，app/skills.js 的 bookSkills；没开着书是空
  },
  emits: ["close"],
  setup(props) {
    const root = ref(null);
    const all = computed(() => props.shelf.data?.skills || []);
    const wanted = ref({ name: "list" }); // list｜add｜see { id }｜look { looked, found } 装之前看｜form { skill } 写和改
    const shown = reactive({ category: "", word: "" });
    const adding = reactive({ linking: false, url: "", looked: null, done: {}, category: "" });
    const seen = computed(() => all.value.find((x) => x.id === wanted.value.id));
    const view = computed(() => {
      const now = wanted.value.name === "see" && !seen.value ? { name: "list" } : wanted.value; // 看着的那一个没了
      return now.name === "list" && !all.value.length ? { name: "add" } : now;
    });
    watch(() => props.shelf.data?.categories, (now) => now?.includes(shown.category) || (shown.category = "")); // 空的分类自己消失

    watch(() => props.shelf.data, () => props.inBook?.load()); // 停用、改名、删掉了一个，那边也变

    // ---- 走到哪一屏 ----
    const go = (name, more = {}) => (wanted.value = { name, ...more });
    function home() {
      Object.assign(adding, { linking: false, url: "", looked: null, done: {}, category: "" });
      go("list");
    }
    const back = computed(() => {
      const { name, skill } = view.value;
      const toAdd = { text: all.value.length ? SKILLS.addTitle : SKILLS.title, go: () => go("add") };
      if (name === "form") return skill ? { text: skill.name, go: () => go("see", { id: skill.id }) } : toAdd;
      if (name === "look") return toAdd;
      return all.value.length && name !== "list" ? { text: SKILLS.all, go: home } : null;
    });
    // 按 Esc 只退一屏；没处退了才关窗口。菜单、确认开着时它们自己先收，事件到不了这里
    function onKey(e) {
      if (e.key !== "Escape" || e.isComposing || !back.value) return;
      e.preventDefault();
      back.value.go();
    }
    onMounted(() => document.addEventListener("keydown", onKey));
    onBeforeUnmount(() => document.removeEventListener("keydown", onKey));
    // 换了一屏，刚才按的按钮没了：焦点留在这一页里
    watch(() => view.value.name, async () => {
      await nextTick();
      if (!root.value?.contains(document.activeElement)) root.value?.focus({ preventScroll: true });
    });

    // ---- 办完说一句 ----
    const said = ref("");
    const freshId = ref("");
    const timers = {};
    function brief(what, value, ms) {
      clearTimeout(timers[what]);
      const cell = { said, freshId }[what];
      cell.value = value;
      timers[what] = setTimeout(() => (cell.value = ""), ms);
    }
    onBeforeUnmount(() => Object.values(timers).forEach(clearTimeout));
    const say = (text) => brief("said", text, SAID_MS);

    // ---- 装、存、删 ----
    // 清单一变，正看着的那一屏可能就收走了，所以说一句、换一屏都在这里做完，不等那一屏再报回来
    async function put(name, work) {
      wanted.value = view.value; // 装上第一个时，别自己跳到清单去
      const over = !!named(all.value, name);
      const made = await work();
      say(over ? SKILLS.saidReplaced(made.name) : SKILLS.saidAdded(made.name));
      brief("freshId", made.id, FRESH_MS);
      Object.assign(shown, { category: "", word: "" });
      return made;
    }
    // 一份里有好几个的、推荐的：装了一个，回去接着挑；一份里的都装完了才回清单
    async function install(looked, found, { name = found.name, when } = {}) {
      const made = await put(name, () => props.actions.add({ token: looked.token, n: found.n, name, when }));
      if (looked.origin) return go("add");
      adding.done[found.n] = made.id;
      if (looked.found.some((x) => !(x.n in adding.done))) go("add");
      else home();
    }
    async function write(cells) {
      const { skill } = view.value;
      if (!skill) return put(cells.name, () => props.actions.write(cells)).then(home);
      await props.actions.edit(skill.id, cells);
      say(SKILLS.saidSaved);
      go("see", { id: skill.id });
    }
    async function remove({ id, name }) {
      await props.actions.remove(id);
      home();
      say(SKILLS.saidRemoved(name));
    }
    // 行上的开关、分类：各行存各行的，前一个还没存完也能按下一个
    const saving = reactive(new Set());
    const rowError = ref("");
    async function onRow(id, work) {
      saving.add(id);
      rowError.value = "";
      try {
        await work();
      } catch (e) {
        rowError.value = reasonOf(e);
      } finally {
        saving.delete(id);
      }
    }
    const turn = (id, on) => onRow(id, () => props.actions.turn(id, on));
    // 正看着某一类时换走，那一行就不见了：说一声去了哪
    const sort = ({ id, name }, category) =>
      onRow(id, async () => {
        const { category: from } = shown;
        const made = await props.actions.sort(id, category);
        if (from && view.value.name === "list" && made.category !== from) say(SKILLS.saidMoved(name, made.category));
      });
    return {
      root, all, view, seen, shown, adding, back, go, home, said, freshId, install, write, remove, turn, sort, saving, rowError,
      searchable: computed(() => all.value.length >= SEARCH_FROM), options: computed(() => choices(props.shelf.data)), COMMON, SKILLS,
      readFound: (path) => props.actions.file({ token: view.value.looked.token, n: view.value.found.n }, path),
    };
  },
  template: `
    <div ref="root" class="sk" tabindex="-1">
      <header class="sk-head">
        <button v-if="back" type="button" class="sk-back ui-one" @click="back.go()">‹ {{ back.text }}</button><b v-else>{{ SKILLS.title }}</b><span class="ui-sp"></span>
        <template v-if="shelf.data && view.name === 'list'">
          <input v-if="searchable" v-model="shown.word" type="text" class="sk-in sk-in--search" :placeholder="SKILLS.search" :aria-label="SKILLS.search">
          <button type="button" class="ui-b1" @click="go('add')">{{ SKILLS.add }}</button></template>
        <button type="button" class="ui-icon ui-icon--s" :aria-label="COMMON.close" :title="COMMON.close" @click="$emit('close')"><Glyph name="close" :size="13" /></button></header>
      <div v-if="shelf.data && (rowError || shelf.error)" class="sk-err sk-err--top" role="alert">{{ rowError || shelf.error }}</div>
      <StateBlock v-if="!shelf.data" class="st-wait" :kind="shelf.error ? 'error' : 'loading'" :text="shelf.error" @retry="shelf.load()" />
      <SkillList v-else-if="view.name === 'list'" :shelf="shelf.data" :shown="shown" :fresh-id="freshId" :saving="saving" @open="go('see', { id: $event })" @turn="turn" @sort="sort">
        <div v-if="inBook?.error" class="sk-err" role="alert">{{ inBook.error }}</div>
        <BookSkills v-if="inBook?.data" :rows="inBook.data.skills" :drop="inBook.drop" /></SkillList>
      <SkillAdd v-else-if="view.name === 'add'" :state="adding" :shelf="shelf.data" :look="actions.look" :install="install" :saving="saving" @sort="sort" @open="(looked, found) => go('look', { looked, found })" @write="go('form')" />
      <SkillView v-else-if="view.name === 'see'" :key="seen.id" :skill="seen" :categories="options" :sorting="shelf.data.sorting.includes(seen.id)" :actions="actions" :remove="() => remove(seen)" @edit="go('form', { skill: $event })" />
      <SkillPreview v-else-if="view.name === 'look'" :looked="view.looked" :found="view.found" :skills="all" :install="(cells) => install(view.looked, view.found, cells)" :read-file="readFound" @back="go('add')" />
      <SkillForm v-else :key="view.skill?.id || 'new'" :skill="view.skill" :skills="all" :work="write" @back="back.go()" />
      <div v-if="said" class="sk-said" role="status">{{ said }}</div>
    </div>`,
};
