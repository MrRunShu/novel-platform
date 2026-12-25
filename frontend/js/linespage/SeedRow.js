import { computed, ref, watch } from "vue";
import { COMMON, LINE } from "../labels/base.js";
import { ConfirmDialog, FormActs, dropDrafts, isKept, useDraft, useTask } from "../ui/index.js";
import SeedMark from "./SeedMark.js";
import { SEED } from "./labels.js";
import { lineVars } from "./lineVars.js";
import { chapterNumber, seedState } from "./model.js";

// 一条伏笔：左边内容，右边「第 2 章 ◖ ····· ◗ 第 7 章」；点一下在下面展开回收的那句和能做的事。
export default {
  components: { ConfirmDialog, FormActs, SeedMark },
  props: {
    seed: { type: Object, required: true },
    line: { type: Object, default: null },
    last: { type: Number, required: true }, // 写完的最后一章
    open: Boolean,
    perform: { type: Function, required: true },
  },
  emits: ["toggle", "edit", "line", "chapter"],
  setup(props, { emit }) {
    const { id } = props.seed;
    const removing = ref(false);
    const met = ref(false); // 刚标为回收：两个半圆对上的动画只放这一次
    const { busy, error, run } = useTask();
    // 填回收章节
    const start = () => ({ no: String(props.seed.planned_close?.no || ""), text: props.seed.closed_text || "" });
    const { draft, open: startClose, save, drop } = useDraft(() => `seed:${id}/close`, start);
    const now = computed(() => seedState(props.seed, props.last));
    const tip = computed(() => {
      const first = now.value.state === "closed" ? SEED.distance(now.value.distance, SEED.tiers[now.value.tier]) : SEED.passed(now.value.passed);
      return `${first} · ${props.line ? props.line.name : LINE.none}`;
    });
    const no = computed(() => chapterNumber(draft.value?.now.no));
    const problem = computed(() => {
      if (no.value === 0) return COMMON.missing(SEED.closedNo);
      if (Number.isNaN(no.value)) return SEED.notNumber;
      return no.value < props.seed.planted.no ? SEED.tooEarly(props.seed.planted.no) : "";
    });
    const act = (type) => props.perform({ type, id });
    const reopen = () => run(() => act("seed-reopen"));
    const remove = async () => (await act("seed-delete"), dropDrafts("seed:" + id));
    const close = () => !problem.value && save(({ text }) => props.perform({ type: "seed-close", id, chapter_no: no.value, text: text.trim() }));
    const onKey = (e) => {
      if (e.isComposing) return;
      if (e.key === "Enter") close();
      if (e.key === "Escape") drop();
    };
    watch(() => !!props.seed.closed, (closed) => (met.value = closed));
    if (isKept(`seed:${id}/close`) && !props.open) emit("toggle"); // 填到一半切走过：回来直接展开
    return { removing, draft, startClose, drop, met, busy, error, now, tip, problem, reopen, remove, close, onKey, lineVars, COMMON, SEED };
  },
  template: `
    <div class="lp-seed" :class="{ 'lp-seed--open': open, 'lp-seed--met': met }" :style="line ? lineVars(line) : null">
      <div class="lp-seed__row">
        <button type="button" class="lp-seed__main" :class="{ 'lp-seed__main--done': seed.closed }" :aria-expanded="open" @click="$emit('toggle')">{{ seed.text }}</button>
        <span class="lp-seed__pair" :title="tip">
          <button type="button" class="lp-seed__ch" @click="$emit('chapter', seed.planted.chapter_id)">{{ COMMON.chapter(seed.planted.no) }}</button>
          <SeedMark :closed="now.state === 'closed'" :width="now.width" />
          <button v-if="now.state === 'closed'" type="button" class="lp-seed__ch lp-seed__ch--end" @click="$emit('chapter', seed.closed.chapter_id)">{{ COMMON.chapter(seed.closed.no) }}</button>
          <span v-else class="lp-seed__open">{{ now.state === 'planned' ? SEED.plan(seed.planned_close.no) : SEED.open }}</span></span>
      </div>
      <div v-if="open" class="lp-seed__more">
        <div v-if="seed.closed ? seed.closed_text : seed.planned_close" class="lp-seed__how"><i class="lp-half lp-half--r lp-half--s" :class="{ 'lp-half--plan': !seed.closed }"></i>
          <span>{{ seed.closed ? SEED.recoveredIn(seed.closed.no, seed.closed_text) : SEED.plan(seed.planned_close.no) + (seed.closed_text ? '：' + seed.closed_text : '') }}</span></div>
        <div class="lp-chips">
          <button v-if="line" type="button" class="lp-chip" @click="$emit('line', line.id)"><i class="lp-half lp-half--s" aria-hidden="true"></i><span class="ui-one">{{ line.name }}</span> ›</button>
          <button type="button" class="lp-chip" @click="$emit('edit')">{{ COMMON.edit }}</button>
          <button v-if="!seed.closed" type="button" class="lp-chip" :class="{ 'lp-chip--on': draft }" :aria-expanded="!!draft" @click="draft ? drop() : startClose()">{{ seed.planned_close ? SEED.changeClose : SEED.close }}</button>
          <button v-if="seed.closed || seed.planned_close" type="button" class="lp-chip" :disabled="busy" @click="reopen">{{ SEED.reopen }}</button>
          <button type="button" class="lp-chip lp-chip--del" @click="removing = true">{{ COMMON.remove }}</button>
        </div>
        <span v-if="error" class="fm-warn" role="alert">{{ error }}</span>
        <div v-if="draft" class="lp-inline lp-inline--solid" role="group" :aria-label="SEED.close" @keydown="onKey">
          <div class="lp-inline__row">
            <label class="fm-f"><span class="fm-lb">{{ SEED.closedNo }}<span class="fm-lb__req">{{ COMMON.required }}</span></span>
              <input v-model="draft.now.no" type="text" inputmode="numeric" class="ui-in lp-num" :aria-label="SEED.closedNo" :disabled="draft.busy"></label>
            <label class="fm-f lp-inline__grow"><span class="fm-lb">{{ SEED.how }}<span class="fm-lb__opt">{{ COMMON.optional }}</span></span>
              <input v-model="draft.now.text" type="text" class="ui-in ui-in--work" :aria-label="SEED.how" :disabled="draft.busy"></label></div>
          <FormActs :busy="draft.busy" :error="draft.error" :need="problem" @submit="close" @cancel="drop" />
        </div>
      </div>
      <ConfirmDialog v-if="removing" :title="SEED.removeTitle(seed.text)" :gone="SEED.removeGone" :kept="SEED.removeKept" :action="COMMON.remove" :work="remove" @done="removing = false" @cancel="removing = false" />
    </div>`,
};
