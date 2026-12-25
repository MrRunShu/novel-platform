import { computed, onMounted, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { Glyph, StateBlock, isKept, reasonOf, refOf } from "../ui/index.js";
import ChangeForm from "./ChangeForm.js";
import ChangeRow from "./ChangeRow.js";
import { changeRows, tracksOf } from "./changes.js";
import { isEscape, useWorld } from "./context.js";
import { ASK, CHANGE, PAGE, PERSON, RELATION } from "./labels.js";
import RelationForm from "./RelationForm.js";
import RelationHead from "./RelationHead.js";

const ADD_STATE = "new:state";
const ADD_RELATION = "new:relation";

// 变化记录：从左边滑出来的抽屉，盖住目录，不挡卡。一行一次：第几章、从什么变成什么、为什么、原文一句。
// target 是谁的（人物或设定的引用）；track 是只看哪一样，空 = 看全部，另有 new:state、new:relation 两种填写。
// 记录点开才取（actions.loadChanges），改过以后自己重取；「现在的值」由外面传回来的世界观更新。
export default {
  components: { ChangeForm, ChangeRow, Glyph, RelationForm, RelationHead, StateBlock },
  props: {
    target: { type: String, required: true },
    track: { type: String, default: "" },
    adding: Boolean, // 一打开就是填写（从正文页「记为变化」过来）
    quote: { type: String, default: "" },
    back: { type: String, default: "" }, // 从谁的卡跳过来的
  },
  emits: ["update:track", "close", "other", "back", "chapter"],
  setup(props, { emit }) {
    const { book, actions, decide, busyRef, askRemove } = useWorld();
    const changes = ref(null);
    const loadError = ref("");
    const freshId = ref("");
    const root = ref(null);
    let asked = 0;
    async function load() {
      const mine = ++asked;
      loadError.value = "";
      try {
        const list = await actions.loadChanges(props.target);
        if (mine === asked) changes.value = list; // 换过人了，晚到的那份不要
      } catch (e) {
        if (mine === asked) loadError.value = reasonOf(e);
      }
    }
    onMounted(() => {
      load();
      root.value.focus({ preventScroll: true });
    });
    watch(() => props.target, () => {
      changes.value = null;
      load();
    });

    const person = computed(() => (props.target.startsWith("person:") ? book.value.thingOf(props.target) : null));
    const owner = computed(() => book.value.resolve(props.target).name);
    const tracks = computed(() => tracksOf(book.value, props.target));
    // 设定只有一样东西会变，不分「只看」和「全部」
    const wanted = computed(() => (person.value ? props.track : "one"));
    const current = computed(() => tracks.value.find((t) => t.key === wanted.value) || null);
    // 正在看的那条关系没了（在这里删的、别处撤销的）：抽屉跟着收
    watch(current, (now, before) => before?.relation && !now && props.track === before.key && emit("close"));
    const view = computed(() => changeRows(changes.value || [], person.value ? props.track : ""));
    const total = computed(() => (changes.value || []).filter((c) => c.chapter && !c.pending).length);
    const labelOf = (key) => tracks.value.find((t) => t.key === key)?.label || "";
    const written = computed(() => book.value.world.last_chapter > 0);

    // ---- 填写：{ change: 要改的那一次，null = 添加 }。填到一半去看别的，回到这一样东西还开着 ----
    const addKey = () => `${props.target}/change@${wanted.value}`;
    const form = ref(null);
    watch([() => props.target, () => props.track], () => (form.value = props.adding || isKept(addKey()) ? { change: null } : null), { immediate: true });
    const editTrack = computed(() => {
      const { change } = form.value || {};
      if (!change) return current.value;
      return tracks.value.find((t) => t.key === change.track) || { key: change.track, label: owner.value, current: change.to, kind: "text" };
    });
    const canAdd = computed(() => written.value && !!current.value && !form.value && current.value.kind !== "affiliation");
    const foot = computed(() => (!written.value ? CHANGE.footUnwritten : canAdd.value || form.value ? CHANGE.footAdd : CHANGE.footAll));
    const subtitle = computed(() => {
      if (!person.value) return CHANGE.onEntry(owner.value);
      if (props.track === ADD_RELATION) return `${owner.value} · ${RELATION.newTitle}`;
      return current.value?.relation ? `${owner.value} · ${current.value.label}` : CHANGE.onPerson(owner.value);
    });

    async function save(body) {
      const { change } = form.value;
      const made = change ? await actions.saveChange(change.id, body) : await actions.createChange({ target: props.target, track: current.value.key, ...body });
      freshId.value = change ? change.id : made.id;
      form.value = null;
      await load();
    }
    async function saveState(body) {
      const made = await actions.createChange({ target: props.target, track: ADD_STATE, ...body });
      emit("update:track", made.track);
      await load();
    }
    const remove = async (change) => (await askRemove({ ...ASK.change, title: ASK.change.title(change.chapter.number) }, refOf("change", change.id), () => actions.removeChange(change.id))) && load();
    const judge = async (verb, change) => (await decide(verb, [refOf("change", change.id)])) && load();
    const goChapter = (c) => c.chapter && !c.chapter.deleted && emit("chapter", c.chapter.id, c.quote || "");
    const close = () => (form.value && !props.adding ? (form.value = null) : emit("close"));
    return {
      root, changes, loadError, form, freshId, load, person, owner, current, view, total, labelOf, addKey, editTrack, canAdd, foot, subtitle, save, saveState, remove, judge, goChapter, close,
      busyRef, book, isEscape, ADD_STATE, ADD_RELATION, CHANGE, PAGE, PERSON, COMMON,
    };
  },
  template: `
    <aside ref="root" class="wp-hv" tabindex="-1" :aria-label="CHANGE.title" @keydown="isEscape($event) && ($event.stopPropagation(), close())">
      <div class="wp-hvh">
        <button v-if="back" type="button" class="ui-lk ui-lk--s wp-backb" :title="PERSON.backTip" @click="$emit('back')">{{ PERSON.backTo(book.nameOf(back)) }}</button>
        <b>{{ CHANGE.title }}</b><span class="ui-one" :title="subtitle">{{ subtitle }}</span><span class="ui-sp"></span>
        <button type="button" class="ui-icon" :title="COMMON.fold" :aria-label="COMMON.fold" @click="$emit('close')"><Glyph name="close" /></button></div>
      <RelationForm v-if="track === ADD_RELATION" :person="person" @made="(id) => { $emit('update:track', 'relation:' + id); load(); }" @cancel="$emit('close')" />
      <ChangeForm v-else-if="track === ADD_STATE" :keep="addKey()" :track="{ label: '', current: '', kind: 'state', good: false }" new-state :owner="owner" :save="saveState" @cancel="$emit('close')" />
      <template v-else>
        <RelationHead v-if="current && current.relation && !form" :key="current.key" :person="person" :relation="current.relation" @other="$emit('other', $event)" />
        <div v-else-if="person && track && current" class="wp-hvf">
          <span class="wp-only ui-one" :title="current.label">{{ CHANGE.only(current.label) }}</span><span class="ui-sp"></span>
          <button v-if="!form && total" type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="$emit('update:track', '')">{{ CHANGE.all(total) }}</button>
          <span class="wp-cur" :title="current.current">{{ CHANGE.current(current.current) }}</span></div>
        <ChangeForm v-if="form && editTrack" :key="form.change ? form.change.id : addKey()" :keep="form.change ? 'change:' + form.change.id + '/edit' : addKey()"
                    :track="editTrack" :change="form.change" :quote="quote" :save="save" @cancel="form = null" />
        <div v-else class="wp-hvl" data-scroll>
          <StateBlock v-if="loadError" kind="error" :text="loadError" @retry="load" />
          <StateBlock v-else-if="!changes" kind="loading" inline />
          <template v-else>
            <ChangeRow v-for="r in view.proposed" :key="r.change.id" class="wp-ai" :row="r" :what="person ? labelOf(r.change.track) : ''" @chapter="goChapter(r.change)">
              <div class="wp-pa"><span>{{ CHANGE.proposal }}</span><span class="ui-sp"></span>
                <button type="button" class="ui-lk ui-lk--s wp-gold" :disabled="busyRef" @click="judge('accept', r.change)">{{ PAGE.confirm }}</button>
                <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busyRef" @click="judge('reject', r.change)">{{ PAGE.ignore }}</button></div></ChangeRow>
            <ChangeRow v-for="r in view.rows" :key="r.change.id" :class="{ 'wp-same': r.sameChapter, 'wp-freshrow': r.change.id === freshId, 'wp-org': !r.change.chapter }"
                       :row="r" :what="person && !track ? labelOf(r.change.track) : ''" @chapter="goChapter(r.change)">
              <div v-if="r.change.chapter" class="wp-ra"><button type="button" :disabled="busyRef" @click="form = { change: r.change }">{{ PAGE.edit }}</button>
                <button type="button" :disabled="busyRef" @click="remove(r.change)">{{ CHANGE.drop }}</button></div></ChangeRow>
            <div v-if="!view.rows.length && !view.proposed.length" class="wp-hint wp-pknone">{{ CHANGE.none }}</div>
          </template>
        </div>
        <div v-if="canAdd" class="wp-addb"><button type="button" class="ui-b1" @click="form = { change: null }">{{ CHANGE.add }}</button></div>
      </template>
      <div class="wp-hvft">{{ foot }}</div>
    </aside>`,
};
