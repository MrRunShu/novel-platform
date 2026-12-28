import { computed, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { Glyph, SkillsUsed } from "../ui/index.js";
import { REPORT, ROW } from "./labels.js";
import { useRowAction, usePanel } from "./panelContext.js";
import WrittenChapter from "./WrittenChapter.js";

const MANY = 5; // 一栏超过这么多条先收着
const SHOWN = 3; // 收着时露出几条

// 一章写好了、重写好了：这一行自己能撤
const UndoRow = {
  props: { row: { type: Object, required: true } },
  setup: (props) => ({ ...useRowAction(props), COMMON, ROW }),
  template: `<span v-if="row.undone" class="ch-was">{{ ROW.undone }}</span><button v-else type="button" class="ch-x" :disabled="busy" :title="error" @click="run('undo')">{{ busy ? COMMON.busy : COMMON.undo }}</button><span v-if="error" class="ch-fail" role="alert">{{ error }}</span>`,
};

// 交代卡的一栏：已更改、AI 代选、AI 已处理、已入库、未更改
const Section = {
  components: { UndoRow },
  props: { section: { type: Object, required: true } },
  setup(props) {
    const all = ref(false);
    const foldable = () => props.section.rows.length > (props.section.summary ? 0 : MANY);
    const shown = () => {
      const { rows, summary } = props.section;
      if (all.value || !foldable()) return rows;
      return summary ? [{ text: summary }] : rows.slice(0, SHOWN);
    };
    return { all, foldable, shown, go: usePanel().go, COMMON, REPORT };
  },
  template: `
    <div class="ch-sec" :class="{ 'ch-sec--kept': section.kind === 'kept' }">
      <span class="ch-sec__label">{{ REPORT.sections[section.kind] }}</span>
      <div v-for="(r, i) in shown()" :key="i" class="ch-sec__row"><span class="ch-sec__text">{{ r.text }}</span>
        <button v-if="r.link" type="button" class="ch-x ch-x--go" @click="go(r.link)">{{ COMMON.see }}</button><UndoRow v-if="r.change_id" :row="r" /></div>
      <button v-if="foldable()" type="button" class="ch-x ch-x--go ch-sec__more" :aria-expanded="all" @click="all = !all">{{ all ? COMMON.fold : section.summary ? REPORT.allOf : REPORT.all(section.rows.length) }}</button>
    </div>`,
};

// 一件大活干完的交代：改了什么、没改什么、接下来一件事。
// latest：是不是最近的一份；working：有活在跑，或者断在半路。最近的一份摊开，开始新活就自动收成一行，以后不再自己弹开。
// 「下一步」只有最近的一份、闲着的时候才给；按钮还要和现在的下一步是同一件：写着「定第 4 章」，点了就得是定第 4 章
export default {
  components: { Glyph, Section, SkillsUsed, WrittenChapter },
  props: { row: { type: Object, required: true }, latest: Boolean, working: Boolean },
  setup(props) {
    const current = computed(() => props.latest && !props.working);
    const open = ref(current.value);
    let shown = current.value; // 摊开过一次了。交代比「做完了」先到一步时，等活真的停下再摊开
    watch(current, (now) => {
      open.value = now && !shown;
      shown ||= now;
    });
    const action = useRowAction(props);
    const { go, next } = usePanel();
    const doable = computed(() => current.value && !!props.row.next?.action && ["kind", "label", "target"].every((key) => props.row.step[key] === next.value?.[key]));
    const goNext = () => (props.row.next.link ? go(props.row.next.link) : action.run("next"));
    const chapters = computed(() => (props.row.written ? [props.row.written] : props.row.chapters || []));
    // 写好了的那一章自己有一张卡，「已更改」那一栏说的是同一件事
    const sections = computed(() => (props.row.written ? props.row.sections.filter((s) => s.kind !== "changed") : props.row.sections));
    return { ...action, chapters, sections, current, open, go, doable, goNext, COMMON, ROW };
  },
  template: `
    <div v-if="!open" class="ch-n">
      <i class="ch-mk ch-mk--ai" aria-hidden="true"></i>
      <button type="button" class="ch-n__main" aria-expanded="false" @click="open = true"><span class="ch-n__text ui-one" :title="row.title">{{ row.title }}</span><Glyph name="down" class="ch-cv" /></button>
      <button v-if="doable" type="button" class="ch-x ch-x--go" :disabled="busy" @click="goNext">{{ row.next.action }}</button>
    </div>
    <div v-else class="ch-rp">
      <i class="ch-mk ch-mk--ai" aria-hidden="true"></i>
      <button type="button" class="ch-rp__head" aria-expanded="true" @click="open = false"><span>{{ row.title }}</span><Glyph name="down" class="ch-cv ch-cv--up" /></button>
      <div v-if="row.body || row.link" class="ch-rp__body">{{ row.body }}<button v-if="row.link" type="button" class="ch-x ch-x--go" @click="go(row.link)">{{ COMMON.see }}</button></div>
      <WrittenChapter v-for="(c, i) in chapters" :key="c.chapter_id" :chapter="c" :named="chapters.length > 1" :unfolded="i === chapters.length - 1" />
      <Section v-for="s in sections" :key="s.kind" :section="s" />
      <SkillsUsed :names="row.skills" />
      <div v-if="current && row.next && (doable || !row.next.action)" class="ch-sec ch-sec--next">
        <span class="ch-sec__label">{{ COMMON.nextStep }}</span>
        <div v-if="row.next.text" class="ch-sec__row"><span class="ch-sec__text">{{ row.next.text }}</span>
          <button v-if="row.next.link" type="button" class="ch-x ch-x--go" @click="go(row.next.link)">{{ COMMON.see }}</button></div>
        <button v-if="doable" type="button" class="ui-b1 ch-sec__do" :disabled="busy" @click="goNext">{{ row.next.action }}</button>
      </div>
      <div v-if="row.undone || (row.change_id && !working)" class="ch-rp__foot">
        <span v-if="row.undone" class="ch-was">{{ ROW.undone }}</span>
        <button v-else type="button" class="ch-x" :disabled="busy" @click="run('undo')">{{ busy ? COMMON.busy : ROW.undoAll }}</button>
      </div>
    </div>
    <div v-if="error" class="ch-fail" role="alert">{{ error }}</div>`,
};
