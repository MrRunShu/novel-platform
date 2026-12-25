import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import { COMMON, MARK } from "../labels/base.js";
import { FormActs, Glyph, ResultMark, SearchBox, StateBlock, refOf, useDraft, useTask } from "../ui/index.js";
import { CHANGE, chapterNo } from "./labels.js";
import { changeBoxPlace, selectedText } from "./selection.js";

const PAGE = 8; // 人多于这么多先搜，一次列这么多
const FIELDS = ["ability", "state", "resource", "relation", "identity"];
const STATES = [
  { id: "up", name: MARK.up, mark: "up" },
  { id: "down", name: MARK.down, mark: "down" },
];

// 这是哪一样东西，写法和世界观页的变化一样（worldpage/changes.js 的 track）；还没有的那一样由后端建
function trackOf({ field, item }) {
  if (field === "identity") return "text:identity";
  if (field === "relation") return refOf("with", item); // 和谁：两人还没有关系时后端先建一条
  return field === "state" || item === null ? refOf("new", field) : refOf("item", item);
}

// 划中正文里的一句「记为变化」：句子上方浮出按钮 → 填写小框 → 底部一条「已记入…」，能撤销。填到一半翻走，再划一句点开，填过的还在。
// 人物（load 的返回）：[{ id, name, in_chapter 本章出现, abilities: [{ id, name }], resources: [{ id, name }] }]，点开小框才去取。
// 交出去的变化和世界观页的 createChange 同一种：{ target（人的引用）, track, chapter_id, start, end, quote, to, good（只有状态有）, why }
export default {
  components: { FormActs, Glyph, ResultMark, SearchBox, StateBlock },
  props: {
    chapter: { type: Object, required: true },
    body: { type: String, required: true },
    main: { type: Function, required: true }, // 取主区、正文两个元素：位置要按它们算
    article: { type: Function, required: true },
    loadPeople: { type: Function, required: true },
    record: { type: Function, required: true },
    undo: { type: Function, required: true },
  },
  emits: ["go"],
  setup(props) {
    const root = ref(null);
    const box = ref(null);
    const picked = ref(null); // 划中的一句和它的位置
    const isOpen = ref(false);
    const { draft, open: openDraft, save: store, drop } = useDraft(() => `read:${props.chapter.id}/change`, () => ({ personId: "", field: "", item: undefined, value: "" }));
    const form = computed(() => draft.value?.now);
    const query = ref("");
    const people = ref([]);
    const reading = reactive(useTask());
    const undoing = reactive(useTask());
    const saved = ref(null); // { change_id, person, text }

    const found = computed(() => people.value.filter((p) => p.name.includes(query.value.trim())).sort((a, b) => Number(!!b.in_chapter) - Number(!!a.in_chapter)));
    const person = computed(() => people.value.find((p) => p.id === form.value.personId) || null);
    const shown = computed(() => {
      const list = found.value.slice(0, PAGE);
      return person.value && !list.includes(person.value) ? [person.value, ...list.slice(1)] : list; // 选中的人一直看得见
    });
    const items = computed(() => {
      const fresh = { id: null, name: CHANGE.fresh };
      const others = () => people.value.filter((p) => p.id !== form.value.personId).map((p) => ({ id: p.id, name: CHANGE.with(p.name) }));
      return { ability: () => [...person.value.abilities, fresh], resource: () => [...person.value.resources, fresh], state: () => STATES, relation: others }[person.value && form.value.field]?.() || [];
    });
    const missing = computed(() => {
      const { field, item, value } = form.value;
      if (!person.value) return COMMON.missing(CHANGE.who);
      if (!field) return COMMON.missing(CHANGE.field);
      if (field !== "identity" && item === undefined) return COMMON.missing(CHANGE.item[field]);
      return value.trim() ? "" : COMMON.missing(CHANGE.value);
    });
    const load = () => reading.run(async () => void (people.value = await props.loadPeople(props.chapter.id)));
    // 焦点先进框里，人读出来以后落到第一个能填的格子
    async function open() {
      openDraft();
      query.value = "";
      saved.value = null;
      isOpen.value = true;
      await nextTick();
      box.value.focus();
      if (!(await load())) return;
      await nextTick();
      if (box.value === document.activeElement) box.value.querySelector("input")?.focus();
    }
    function close() {
      isOpen.value = false;
      picked.value = null;
    }
    const cancel = () => (close(), drop());
    function choose(field, value) {
      form.value[field] = value;
      if (field !== "item") form.value.item = undefined; // 换了人或换了项目，原来挑的那一项不作数
    }
    async function save() {
      if (missing.value) return;
      const { start, end, quote } = picked.value;
      const { field, item, value } = form.value;
      const { id, name } = person.value;
      const { chapter } = props;
      const to = value.trim();
      const good = field === "state" ? item === "up" : null;
      const made = await store((now) => props.record({ target: refOf("person", id), track: trackOf(now), chapter_id: chapter.id, start, end, quote, to, good, why: "" }));
      if (!made) return;
      saved.value = { change_id: made.change_id, person: refOf("person", id), text: CHANGE.done(name, CHANGE.fields[field], to, chapterNo(chapter)) };
      window.getSelection()?.removeAllRanges();
      close();
    }
    const revoke = async () => (await undoing.run(() => props.undo(saved.value.change_id))) && (saved.value = null);

    // 松开鼠标（或用键盘选完）才看划中了什么。填写时不跟着变
    const onSelect = (e) => {
      if (isOpen.value || root.value?.contains(e.target)) return;
      setTimeout(() => {
        const hit = props.article() && !isOpen.value && selectedText(props.article(), props.body);
        picked.value = hit ? { ...hit, place: changeBoxPlace(hit.rect, props.main(), props.article()) } : null;
      });
    };
    const onKeyUp = (e) => e.shiftKey && onSelect(e);
    const onScroll = () => !isOpen.value && (picked.value = null); // 滚动以后按钮的位置就不对了
    const onEsc = (e) => {
      if (e.key !== "Escape" || e.isComposing || !isOpen.value) return;
      e.preventDefault();
      cancel();
    };
    const listen = (how) => {
      document[how]("mouseup", onSelect);
      document[how]("keyup", onKeyUp);
      document[how]("keydown", onEsc);
    };
    const area = props.main();
    onMounted(() => {
      listen("addEventListener");
      area.addEventListener("scroll", onScroll, true);
    });
    onBeforeUnmount(() => {
      listen("removeEventListener");
      area.removeEventListener("scroll", onScroll, true);
    });
    return { root, box, picked, isOpen, draft, form, query, people, found, shown, items, missing, reading, undoing, saved, load, open, cancel, choose, save, revoke, chapterNo, CHANGE, COMMON, FIELDS, PAGE };
  },
  template: `
    <div ref="root" class="rp-change">
      <button v-if="picked && !isOpen" type="button" class="rp-mark" :style="{ left: picked.place.button.left + 'px', top: picked.place.button.top + 'px' }" @click="open">{{ CHANGE.title }}</button>
      <div v-if="isOpen && draft" ref="box" class="rp-note-box" role="dialog" tabindex="-1" :aria-label="CHANGE.title" data-scroll="page"
           :style="{ left: picked.place.panel.left + 'px', top: picked.place.panel.top + 'px', maxHeight: picked.place.panel.maxHeight + 'px' }">
        <div class="rp-box__head">{{ CHANGE.title }}<span>{{ chapterNo(chapter) }}</span></div>
        <div class="rp-box__quote" :title="picked.quote">{{ picked.quote }}</div>
        <StateBlock v-if="reading.error" kind="error" :text="reading.error" @retry="load" />
        <StateBlock v-else-if="reading.busy" kind="loading" inline />
        <p v-else-if="!people.length" class="rp-note">{{ CHANGE.noPeople }}</p>
        <template v-else>
          <div class="rp-ask" role="group" :aria-label="CHANGE.who"><span>{{ CHANGE.who }}</span>
            <SearchBox v-if="people.length > PAGE" v-model="query" :label="CHANGE.search" small />
            <div class="rp-options">
              <button v-for="p in shown" :key="p.id" type="button" class="rp-option" :class="{ 'rp-option--on': form.personId === p.id }" :aria-pressed="form.personId === p.id" @click="choose('personId', p.id)"><span class="ui-one">{{ p.name }}</span></button>
              <span v-if="found.length > PAGE" class="rp-options__note">{{ COMMON.more(found.length - PAGE) }}</span><span v-if="!found.length" class="rp-options__note">{{ COMMON.noMatch }}</span></div></div>
          <div class="rp-ask" role="group" :aria-label="CHANGE.field"><span>{{ CHANGE.field }}</span><div class="rp-options">
            <button v-for="f in FIELDS" :key="f" type="button" class="rp-option" :class="{ 'rp-option--on': form.field === f }" :aria-pressed="form.field === f" @click="choose('field', f)">{{ CHANGE.fields[f] }}</button></div></div>
          <div v-if="items.length" class="rp-ask" role="group" :aria-label="CHANGE.item[form.field]"><span>{{ CHANGE.item[form.field] }}</span>
            <div class="rp-options rp-options--many" data-scroll="list">
              <button v-for="o in items" :key="o.id" type="button" class="rp-option" :class="{ 'rp-option--on': form.item === o.id }" :aria-pressed="form.item === o.id" @click="choose('item', o.id)">
                <ResultMark v-if="o.mark" :kind="o.mark" /><span class="ui-one">{{ o.name }}</span></button></div></div>
          <label class="rp-ask"><span>{{ CHANGE.value }}</span><input v-model="form.value" type="text" class="ui-in" :disabled="draft.busy" @keydown.enter="!$event.isComposing && save()"></label>
        </template>
        <FormActs :busy="draft.busy" :error="draft.error" :need="missing" @submit="save" @cancel="cancel" />
      </div>
      <div v-if="saved" class="rp-saved" role="status"><span class="rp-saved__text">{{ undoing.error || saved.text }}</span>
        <button type="button" @click="$emit('go', saved.person)">{{ COMMON.see }}</button><button type="button" :disabled="undoing.busy" @click="revoke">{{ COMMON.undo }}</button>
        <button type="button" :aria-label="COMMON.close" :title="COMMON.close" @click="saved = null"><Glyph name="close" :size="12" /></button></div>
    </div>`,
};
