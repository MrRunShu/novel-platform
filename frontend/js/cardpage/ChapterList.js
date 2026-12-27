import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { COMMON, circled } from "../labels/base.js";
import { KindTag, useTask } from "../ui/index.js";
import { CHAPTERS } from "./labels.js";
import { chapterGroups, marksOf } from "./model.js";

const MARKS = 3; // 一行右边最多摆几个记号

// 「章节」页签：按阶段分组的清单，点一章就地变成正文。最后一行是接着要定的那一件。
// 章很多时前面的阶段先收着。一打开停在最后写的那一章；从正文回来，停在刚看过的那一章（at）。
export default {
  components: { KindTag },
  props: {
    story: { type: Object, required: true }, // route/stageStory.js 的 storyOf
    stale: { type: Set, required: true }, // 剧情改过、正文没跟上的章
    marked: { type: String, default: "" }, // 标出来的一章
    at: { type: String, default: "" },
    busy: Boolean, // AI 正在这张卡上干活：先不能再开始一件
    perform: { type: Function, required: true },
  },
  emits: ["open"],
  setup(props) {
    const root = ref(null);
    const folds = reactive({}); // 阶段 id → 他自己开合过的
    const { busy: doing, error, run } = useTask();
    const groups = computed(() => chapterGroups(props.story).map((g) => ({ ...g, folded: folds[g.id] ?? g.folded })));
    const toggle = (g) => (folds[g.id] = !g.folded);
    const act = (action) => run(() => props.perform(action), action.type + (action.chapterId || ""));
    const status = (g) => {
      if (!g.chapters.length) return CHAPTERS.none;
      return CHAPTERS.range(g.from, g.to) + (!g.stage ? "" : g.last && !g.stage.ended && !props.story.finished ? CHAPTERS.open : CHAPTERS.ended);
    };
    const marks = (c) => {
      const all = marksOf(c);
      return { shown: all.slice(0, MARKS), more: Math.max(0, all.length - MARKS) };
    };
    onMounted(async () => {
      const group = groups.value.find((g) => g.chapters.some((c) => c.id === props.at));
      if (group?.folded) folds[group.id] = false;
      await nextTick();
      const box = root.value;
      if (!box) return;
      const row = props.at && box.querySelector(`[data-chapter="${props.at}"]`);
      if (row) row.scrollIntoView({ block: "center" });
      else box.scrollTop = box.scrollHeight;
    });
    return { root, groups, toggle, act, doing, error, status, marks, circled, COMMON, CHAPTERS };
  },
  template: `
    <div v-if="!groups.length" class="cp-empty"><i class="cp-empty__mark" aria-hidden="true">1</i><b>{{ CHAPTERS.empty }}</b><span>{{ CHAPTERS.emptyText }}</span></div>
    <div v-else ref="root" class="cp-list" data-scroll="list">
      <section v-for="g in groups" :key="g.id" class="cp-grp" :aria-label="g.stage ? g.stage.name : CHAPTERS.noStage">
        <button type="button" class="cp-grp__head" :aria-expanded="!g.folded" @click="toggle(g)"><i aria-hidden="true">{{ g.folded ? '▸' : '▾' }}</i>
          <b class="ui-serif ui-one">{{ g.stage ? circled(g.stage.no) + ' ' + (g.stage.name || CHAPTERS.unnamed) : CHAPTERS.noStage }}</b><span class="cp-grp__at">{{ status(g) }}</span>
          <span v-if="g.stage && g.stage.goal" class="cp-grp__goal ui-one" :title="g.stage.goal">{{ CHAPTERS.goal(g.stage.goal) }}</span></button>
        <template v-if="!g.folded">
          <template v-for="c in g.chapters" :key="c.id">
            <div v-if="c.state === 'empty'" class="cp-row cp-row--empty" :data-chapter="c.id">
              <button type="button" class="cp-row__main" @click="$emit('open', c.id)"><i class="cp-row__no">{{ c.no }}</i><span class="cp-row__plain ui-one" :title="c.title">{{ c.title ? c.title + ' · ' : '' }}{{ CHAPTERS.planned }}</span></button>
              <button type="button" class="cp-sb" :disabled="busy || !!doing" @click="act({ type: 'write-chapter', chapterId: c.id })">{{ CHAPTERS.write }}</button>
              <button type="button" class="cp-tb" :title="CHAPTERS.removeTip" :disabled="busy || !!doing" @click="act({ type: 'remove-chapter', chapterId: c.id })">{{ COMMON.remove }}</button></div>
            <button v-else type="button" class="cp-row" :class="{ 'cp-row--turn': c.turning, 'cp-row--at': c.id === marked }" :data-chapter="c.id" @click="$emit('open', c.id)">
              <i class="cp-row__no">{{ c.no }}</i><span class="cp-row__title ui-serif ui-one" :title="c.title">{{ c.title || COMMON.unnamed }}</span>
              <em v-if="c.turning" class="cp-tag cp-tag--turn">{{ CHAPTERS.turn }}</em>
              <em v-if="c.state === 'writing'" class="cp-tag cp-tag--ai">{{ CHAPTERS.writing }}</em><em v-else-if="c.state === 'broken'" class="cp-tag cp-tag--broke">{{ CHAPTERS.broken }}</em>
              <em v-if="stale.has(c.id)" class="cp-tag cp-tag--stale" :title="CHAPTERS.staleTip">{{ CHAPTERS.stale }}</em>
              <span class="cp-row__text ui-one">{{ c.content }}</span>
              <span class="cp-row__marks"><KindTag v-for="k in marks(c).shown" :key="k" :kind="k" /><small v-if="marks(c).more">{{ CHAPTERS.more(marks(c).more) }}</small></span>
              <span class="cp-row__go">{{ c.state === 'broken' ? CHAPTERS.resume : CHAPTERS.read }}</span></button>
          </template>
          <div v-if="g.last && story.next" class="cp-row cp-row--empty" data-next="chapter"><i class="cp-row__no">{{ story.next.no }}</i><span class="cp-row__plain">{{ CHAPTERS.next }}</span>
            <button type="button" class="cp-sb" :disabled="busy || !!doing" @click="act({ type: 'next' })">{{ CHAPTERS.settle(story.next.no) }}</button></div>
          <div v-else-if="g.last && story.ended && !story.finished" class="cp-row cp-row--empty" data-next="stage"><i class="cp-row__no cp-row__no--ok" aria-hidden="true">✓</i><span class="cp-row__plain">{{ CHAPTERS.stageDone }}</span>
            <button type="button" class="cp-sb" :disabled="busy || !!doing" @click="act({ type: 'next' })">{{ CHAPTERS.nextStage }}</button></div>
        </template>
      </section>
      <span v-if="error" class="fm-warn cp-list__error" role="alert">{{ error }}</span>
    </div>`,
};
