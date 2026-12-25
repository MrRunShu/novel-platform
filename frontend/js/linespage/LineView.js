import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { ConfirmDialog, Glyph, LinePicker, dropDrafts, isKept, refOf, useTask } from "../ui/index.js";
import LineColors from "./LineColors.js";
import LineForm from "./LineForm.js";
import LineTrack from "./LineTrack.js";
import { lineVars } from "./lineVars.js";
import SeedMark from "./SeedMark.js";
import { CHAPTERS, DETAIL, FORM, LIST, SEED, lineStatus, relationLong } from "./labels.js";
import { relationList, seedState } from "./model.js";

// 一条线自己的画面：回列表和前后切换、这条线是谁、剧情走向、相关伏笔和关联故事线。
// 编辑、更换颜色、⋯、合并都在同一个位置原地展开，同时只开一个（panel）。
export default {
  components: { ConfirmDialog, Glyph, LineColors, LineForm, LinePicker, LineTrack, SeedMark },
  props: {
    line: { type: Object, required: true }, // 带 stat
    lines: { type: Array, required: true }, // 全部的线，带 stat
    siblings: { type: Array, required: true }, // 列表当前的筛选和顺序，给「上一条、下一条」
    seeds: { type: Array, required: true },
    cards: { type: Array, required: true },
    progress: { type: Object, required: true },
    stepId: { type: String, default: "" },
    perform: { type: Function, required: true },
  },
  emits: ["update:stepId", "back", "line", "seeds", "seed", "go"],
  setup(props) {
    const self = refOf("line", props.line.id);
    const panel = ref(isKept(self + "/form") ? "edit" : ""); // edit | color | more | merge；改到一半切走，回来还开着
    const asking = ref(null); // 正在问：{ into: 并入哪条线 } 合并；{} 删除
    const { busy, error, run, clear } = useTask();
    const status = computed(() => lineStatus(props.line.stat));
    const at = computed(() => props.siblings.findIndex((l) => l.id === props.line.id));
    const ownSeeds = computed(() => props.seeds.filter((s) => s.line_id === props.line.id).sort((a, b) => a.planted.no - b.planted.no).map((s) => ({ ...s, now: seedState(s, props.progress.last) })));
    const relations = computed(() => relationList(props.line, props.lines));
    const mergeable = computed(() => props.lines.filter((l) => l.id !== props.line.id && !l.closed));
    const toggle = (name) => {
      clear();
      panel.value = panel.value === name ? "" : name;
    };
    // 成了才收起；失败时原地写原因
    const act = async (action) => {
      const ok = await run(() => props.perform(action));
      if (ok) panel.value = "";
      return ok;
    };
    const ask = (what) => {
      panel.value = "";
      asking.value = what;
    };
    // 合并、删除做完，这条线就没了
    const drop = async () => {
      const { into } = asking.value;
      await props.perform(into ? { type: "line-merge", id: props.line.id, into_id: into.id } : { type: "line-delete", id: props.line.id });
      dropDrafts(self);
    };
    const words = computed(() => {
      const { name, steps } = props.line;
      const { into } = asking.value;
      if (into) return { title: DETAIL.mergeTitle(name, into.name), gone: DETAIL.mergeGone, kept: DETAIL.mergeKept(steps.length, into.name), action: DETAIL.mergeDo };
      return { title: DETAIL.removeTitle(name), gone: DETAIL.removeGone, kept: DETAIL.removeKept(steps.length), action: DETAIL.remove };
    });
    const edit = async (draft) => {
      await props.perform({ type: "line-edit", id: props.line.id, name: draft.name, intro: draft.intro });
      panel.value = "";
    };
    const seedEnd = { closed: (s) => COMMON.chapter(s.closed.no) + SEED.recovered, planned: (s) => SEED.plan(s.planned_close.no), open: () => SEED.open };
    const seedWhere = (s) => `${COMMON.chapter(s.planted.no)}${SEED.planted} · ` + seedEnd[s.now.state](s);
    return { self, panel, asking, ask, words, drop, busy, error, status, at, ownSeeds, relations, mergeable, toggle, act, edit, seedWhere, lineVars, relationLong, CHAPTERS, COMMON, DETAIL, FORM, LIST };
  },
  template: `
    <div class="lp-one" :style="lineVars(line)" data-scroll="page">
      <div class="lp-nav">
        <button type="button" class="ui-lk ui-lk--gray lp-nav__back" @click="$emit('back')"><Glyph name="left" :size="12" />{{ DETAIL.back }}</button>
        <span class="ui-sp"></span>
        <button v-if="at > 0" type="button" class="lp-nav__to" :title="DETAIL.prev" @click="$emit('line', siblings[at - 1].id)">
          <Glyph name="left" :size="12" /><i class="lp-sw" :style="{ background: siblings[at - 1].color }"></i><span class="ui-one">{{ siblings[at - 1].name }}</span></button>
        <span class="ui-pm lp-nav__pos">{{ at + 1 }} / {{ siblings.length }}</span>
        <button v-if="at < siblings.length - 1" type="button" class="lp-nav__to" :title="DETAIL.next" @click="$emit('line', siblings[at + 1].id)">
          <i class="lp-sw" :style="{ background: siblings[at + 1].color }"></i><span class="ui-one">{{ siblings[at + 1].name }}</span><Glyph name="right" :size="12" /></button>
      </div>
      <div class="lp-who">
        <i class="lp-who__bar" aria-hidden="true"></i>
        <div class="lp-who__text">
          <div class="lp-who__top"><h2>{{ line.name }}</h2><span v-if="line.closed" class="ui-kd">{{ LIST.closed }}</span>
            <span class="lp-status__main" :class="'lp-status__main--' + line.stat.tier">{{ status.main }}</span><span class="ui-pm">{{ status.more }}</span></div>
          <div class="lp-who__intro">{{ line.intro }}</div>
          <div v-if="line.people?.length" class="lp-people">{{ DETAIL.people(line.people) }}</div>
        </div>
        <div class="lp-who__acts">
          <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :aria-expanded="panel === 'edit'" @click="toggle('edit')">{{ COMMON.edit }}</button>
          <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :aria-expanded="panel === 'color'" @click="toggle('color')">{{ DETAIL.recolor }}</button>
          <button v-if="line.closed" type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busy" @click="act({ type: 'line-reopen', id: line.id })">{{ DETAIL.reopen }}</button>
          <button type="button" class="ui-icon ui-icon--s" :aria-label="DETAIL.more" :title="DETAIL.more" :aria-expanded="panel === 'more'" @click="toggle('more')"><Glyph name="more" /></button>
        </div>
      </div>
      <div v-if="panel === 'more'" class="lp-chips lp-chips--end">
        <button type="button" class="lp-chip" :disabled="!mergeable.length" @click="toggle('merge')">{{ DETAIL.merge }}</button>
        <button type="button" class="lp-chip lp-chip--del" @click="ask({})">{{ DETAIL.remove }}</button>
      </div>
      <LineForm v-if="panel === 'edit'" class="lp-inline--solid" :keep="self + '/form'" :title="FORM.edit" :line="line" :names="lines.filter((l) => l.id !== line.id).map((l) => l.name)"
                :submit-text="COMMON.save" :busy-text="COMMON.saving" :save="edit" @cancel="panel = ''" />
      <div v-if="panel === 'color'" class="lp-chips"><LineColors :value="line.color" :disabled="busy" @pick="act({ type: 'line-color', id: line.id, color: $event })" /></div>
      <div v-if="panel === 'merge'" class="lp-pick" role="group" :aria-label="DETAIL.mergeInto(line.name)">
        <span class="lp-pick__ask">{{ DETAIL.mergeInto(line.name) }}</span><LinePicker :lines="mergeable" @pick="ask({ into: lines.find((l) => l.id === $event) })" />
        <button type="button" class="ui-lk ui-lk--s ui-lk--gray lp-pick__no" @click="panel = ''">{{ COMMON.cancel }}</button>
      </div>
      <span v-if="error" class="fm-warn" role="alert">{{ error }}</span>

      <LineTrack :line="line" :lines="lines" :cards="cards" :step-id="stepId" :perform="perform" @update:step-id="$emit('update:stepId', $event)" @go="$emit('go', $event)" />

      <div class="lp-foot">
        <section class="lp-foot__col" :aria-label="DETAIL.seeds">
          <div class="lp-foot__head">
            <span class="ui-kick">{{ DETAIL.seeds }}</span><span v-if="ownSeeds.length" class="ui-pm">{{ DETAIL.seedsMeta(ownSeeds.length, ownSeeds.filter((s) => !s.closed).length) }}</span>
            <span class="ui-sp"></span><button type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="$emit('seeds')">{{ DETAIL.allSeeds }}</button></div>
          <button v-for="s in ownSeeds" :key="s.id" type="button" class="lp-foot__row" :title="s.text" @click="$emit('seed', s.id)">
            <SeedMark class="lp-foot__mark" small :closed="!!s.closed" /><span class="lp-foot__text ui-serif ui-one">{{ s.text }}</span><span class="ui-pm">{{ seedWhere(s) }}</span></button>
          <div v-if="!ownSeeds.length" class="lp-foot__none">{{ DETAIL.noSeeds }}</div>
        </section>
        <section class="lp-foot__col" :aria-label="DETAIL.relations">
          <div class="lp-foot__head"><span class="ui-kick">{{ DETAIL.relations }}</span><span v-if="relations.length" class="ui-pm">{{ DETAIL.relationsMeta(relations.length) }}</span></div>
          <button v-for="(r, i) in relations" :key="i" type="button" class="lp-foot__row" :title="r.line.name" @click="$emit('line', r.line.id)">
            <i class="lp-sw" :style="{ background: r.line.color }"></i><b class="ui-serif ui-one">{{ r.line.name }}</b>
            <span class="lp-foot__note ui-one">{{ relationLong(r, CHAPTERS.of(r.step.chapters)) }}</span><Glyph name="right" :size="12" /></button>
          <div v-if="!relations.length" class="lp-foot__none">{{ DETAIL.noRelations }}</div>
        </section>
      </div>
      <ConfirmDialog v-if="asking" v-bind="words" :work="drop" @done="asking = null" @cancel="asking = null" />
    </div>`,
};
