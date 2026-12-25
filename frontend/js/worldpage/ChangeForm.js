import { computed, ref } from "vue";
import { FormActs, Glyph, useForm } from "../ui/index.js";
import { findChapters } from "./changes.js";
import { isEnter, isEscape, useWorld } from "./context.js";
import GoodPick from "./GoodPick.js";
import { CHANGE, PAGE, PEDIT, RELATION, STATUSES } from "./labels.js";
import Picks from "./Picks.js";

// 添加一次变化、修改这一次、添加状态，三种共用。keep：没存的字记在哪。
// track 来自 changes.js 的 tracksOf；change 是要改的那一次；没有就是添加。newState：这个人身上新的状态。
// quote：从正文页带来的原文（只有那边能划句子），这里只能去掉。
export default {
  components: { FormActs, Glyph, GoodPick, Picks },
  directives: { focus: { mounted: (el) => el.focus() } },
  props: {
    keep: { type: String, required: true },
    track: { type: Object, required: true },
    change: { type: Object, default: null },
    newState: Boolean,
    owner: { type: String, default: "" },
    quote: { type: String, default: "" },
    save: { type: Function, required: true },
  },
  emits: ["cancel"],
  setup(props, { emit }) {
    const { chapters } = useWorld();
    const start = () => {
      const { change, track } = props;
      const latest = findChapters(chapters.value, "")[0];
      return {
        chapterId: change ? change.chapter?.id ?? null : latest?.id ?? null,
        to: change?.to || "", why: change?.why || "", quote: change?.quote || props.quote,
        ended: !!change?.ended, good: change?.good ?? track.good ?? false,
        status: change?.status || track.status || null, // 只有资源有：持有、待卖……
      };
    };
    const { draft, form, save, cancel } = useForm(() => props.keep, start, emit);
    if (props.quote) form.value.quote = props.quote; // 上次写到一半，这次从正文页带来了新的一句
    const choosing = ref(false);
    const query = ref("");
    const isState = computed(() => props.newState || props.track.kind === "state");
    const chapter = computed(() => chapters.value.find((c) => c.id === form.value.chapterId) || null);
    const found = computed(() => findChapters(chapters.value, query.value));
    const toLabel = computed(() => (props.newState ? CHANGE.toState : CHANGE.to));
    const placeholder = computed(() => {
      if (form.value.ended) return CHANGE.ended;
      if (props.newState) return PEDIT.statePlaceholder;
      if (props.track.kind === "relation") return RELATION.nowPlaceholder;
      return props.track.kind === "number" ? CHANGE.numberPlaceholder((props.track.value || 0) + 5) : CHANGE.to;
    });
    // 没有数量的资源，变的就是它的状态，不用再打字
    const byStatus = computed(() => props.track.kind === "status");
    const problem = computed(() => {
      const { ended, to, status } = form.value;
      const noChange = byStatus.value ? !props.change && status === props.track.status : !ended && !to.trim();
      const missing = PAGE.missing(!chapter.value && CHANGE.chapterMissing, noChange && toLabel.value);
      return missing || (props.track.kind === "number" && !/^\d+$/.test(to.trim()) ? CHANGE.numberOnly : "");
    });
    function choose(c) {
      if (c.id !== form.value.chapterId) form.value.quote = ""; // 原文是那一章里的，换了章就不对了
      form.value.chapterId = c.id;
      choosing.value = false;
      query.value = "";
    }
    const submit = () =>
      !problem.value &&
      save(({ chapterId, to, ended, good, status, why, quote }) =>
        props.save({ chapter_id: chapterId, to: ended || byStatus.value ? "" : to.trim(), ended, good: isState.value ? good : null, status, why: why.trim(), quote }),
      );
    const title = computed(() => (props.newState ? CHANGE.stateTitle : props.change ? CHANGE.editTitle : CHANGE.addTitle));
    const about = computed(() => (props.newState ? CHANGE.stateWhat(props.owner) : CHANGE.what(props.track.label, props.track.current)));
    return { draft, form, byStatus, choosing, query, isState, chapter, found, toLabel, placeholder, problem, choose, submit, cancel, title, about, isEnter, isEscape, CHANGE, PAGE, STATUSES, PEDIT };
  },
  template: `
    <form class="wp-af" data-scroll @submit.prevent="submit" @keydown="isEscape($event) && ($event.stopPropagation(), choosing ? (choosing = false) : cancel())">
      <div class="wp-afh"><b>{{ title }}</b><span>{{ about }}</span></div>
      <div class="fm-f"><span class="fm-lb">{{ CHANGE.from }}<span class="fm-lb__req">{{ PAGE.required }}</span></span>
        <button type="button" class="wp-chs" :aria-expanded="choosing" :disabled="draft.busy" @click="choosing = !choosing">
          <span class="ui-one">{{ chapter ? PAGE.chapter(chapter.number) + '　' + chapter.name : CHANGE.choose }}</span><Glyph name="down" /></button>
        <div v-if="choosing" class="wp-chd">
          <input v-model="query" v-focus type="text" class="ui-in ui-in--s" :placeholder="CHANGE.searchChapter" :aria-label="CHANGE.searchChapter" @keydown.enter.prevent="isEnter($event) && found[0] && choose(found[0])">
          <div class="wp-chl">
            <button v-for="c in found" :key="c.id" type="button" class="wp-cho" :class="{ 'wp-on': c.id === form.chapterId }" @click="choose(c)"><span>{{ PAGE.chapter(c.number) }}</span><i class="ui-one">{{ c.name }}</i></button>
            <span v-if="!found.length" class="wp-hint">{{ CHANGE.noChapter }}</span></div></div></div>
      <div v-if="track.status" class="fm-f"><span class="fm-lb">{{ byStatus ? CHANGE.to : CHANGE.status }}</span><Picks v-model="form.status" :options="STATUSES" :label="CHANGE.status" :disabled="draft.busy" /></div>
      <div v-if="!byStatus" class="fm-f">
        <label class="fm-f"><span class="fm-lb">{{ toLabel }}<span class="fm-lb__req">{{ PAGE.required }}</span></span>
          <input v-model="form.to" type="text" class="ui-in ui-in--s" :placeholder="placeholder" :disabled="draft.busy || form.ended"></label>
        <GoodPick v-if="isState && !form.ended" v-model="form.good" />
        <button v-if="isState && !newState" type="button" class="wp-opt wp-endb" :class="{ 'wp-on': form.ended }" :aria-pressed="form.ended" @click="form.ended = !form.ended">{{ CHANGE.ended }}</button></div>
      <label class="fm-f"><span class="fm-lb">{{ CHANGE.why }}<span class="fm-lb__opt">{{ PAGE.optional }}</span></span><input v-model="form.why" type="text" class="ui-in ui-in--s" :disabled="draft.busy"></label>
      <div v-if="form.quote" class="fm-f"><span class="fm-lb">{{ CHANGE.quote }}</span>
        <div class="wp-hve"><span class="wp-quote wp-grow">{{ form.quote }}</span><button type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="form.quote = ''">{{ PEDIT.drop }}</button></div></div>
      <FormActs :busy="draft.busy" :error="draft.error" :need="problem" @cancel="cancel" />
    </form>`,
};
