import { computed, onBeforeUnmount, onMounted, ref, useModel, watch } from "vue";
import { STAGE_ROUTE } from "../labels/stageRoute.js";
import { lineMap } from "../ui/index.js";
import { uiScale } from "../uiScale.js";
import StageLineCard from "./StageLineCard.js";
import StageLineList from "./StageLineList.js";
import StageRouteLow from "./StageRouteLow.js";
import StageRouteMap from "./StageRouteMap.js";
import StageRoutePanel from "./StageRoutePanel.js";
import { ALL, segmentOf, segmentsOf } from "./stageLayout.js";
import { chaptersOnLine, cut, legendOf, lineStory, storyOf } from "./stageStory.js";
import { useStageTip } from "./stageTip.js";

const CARD_AFTER = 450; // 在一条线上停这么久才出小卡片

// 故事卡页的剧情路线图。只收数据、往外说动作，不发请求。撑开哪一截、旁边看着哪一章，它自己管。
// 会自己动的几处：右边开始定阶段卡，全合上；定好一张阶段卡、开始定这一章，撑开最后一截；写完一章，新的点弹出来。
// 对外的方法：locate(chapterId) 把图走到那一章并闪几下；showPerson({ ref, name }) 圈出这个人出场的章。
export default {
  components: { StageLineCard, StageLineList, StageRouteLow, StageRouteMap, StageRoutePanel },
  props: {
    size: { type: String, default: "big" }, // v-model:size。big 大图｜low 压矮｜off 收起
    route: { type: Object, required: true }, // GET /cards/{卡}/route 的回复，原样给
    premise: { type: String, default: "" }, // 卡纲，写在起点旁边
    lines: { type: Array, default: () => [] }, // 全书的故事线：{ id, name, intro, color, seeds }，book/shapes.js 的 toLine
    writing: { type: String, default: "" }, // 正在写哪一章（章 id），没在写是空
    reading: { type: String, default: "" }, // 下面开着哪一章的正文（章 id），没开是空。压矮时标出来
    draft: { type: Object, default: null }, // 右边正摆着的草稿：{ kind: "stage"｜"chapter"｜"turn", name }，没有是 null
    finished: Boolean, // 作者说这张故事卡写完了
  },
  emits: ["update:size", "read", "next", "suggest-turn", "revise", "discuss"],
  setup(props, { emit }) {
    const size = useModel(props, "size");
    const story = computed(() => storyOf(props.route, props));
    const segs = computed(() => segmentsOf(story.value));
    const lines = computed(() => lineMap(props.lines));

    // ---- 撑开哪一截 ----
    const lastKey = () => segs.value[segs.value.length - 1]?.key || null;
    const wanted = ref(props.draft?.kind === "stage" || !props.draft ? null : lastKey());
    const open = computed(() => (wanted.value === ALL || segs.value.some((g) => g.key === wanted.value) ? wanted.value : null));
    watch(() => props.draft?.kind, (kind) => {
      if (kind) wanted.value = kind === "stage" ? null : lastKey();
    });
    watch(() => story.value.stages.length, (now, was) => {
      if (now > was) wanted.value = lastKey();
    });
    watch(() => props.finished, (now) => now && (wanted.value = null));

    // ---- 点着的一章、一条插曲、一张阶段卡 ----
    const picked = ref(null); // { type, id, chapterId }
    const focus = ref("");
    const about = computed(() => {
      if (!picked.value) return null;
      const { type, id, chapterId } = picked.value;
      const stage = type === "stage" ? story.value.stages.find((s) => s.id === id) : null;
      if (type === "stage") return stage && { type, stage };
      const chapter = story.value.chapters.find((c) => c.id === chapterId);
      if (type === "chapter") return chapter && { type, chapter };
      const aside = chapter?.asides.find((q) => q.id === id);
      return aside ? { type, chapter, aside } : null;
    });
    function goTo(chapterId) {
      const key = segmentOf(segs.value, chapterId);
      if (!key) return;
      size.value = "big";
      focus.value = chapterId;
      if (wanted.value !== ALL) wanted.value = key;
    }
    function show(type, id, chapterId = id) {
      picked.value = { type, id, chapterId };
      if (type !== "stage") goTo(chapterId);
    }
    function close() {
      picked.value = null;
      focus.value = "";
    }
    function setOpen(key) {
      focus.value = "";
      wanted.value = key;
    }
    function locate(chapterId) {
      picked.value = null;
      goTo(chapterId);
    }

    // ---- 圈出一个人出场的章 ----
    const person = ref(null);
    const marked = computed(() => new Set(person.value ? story.value.chapters.filter((c) => c.state === "done" && c.people.some((p) => p.ref === person.value.ref)).map((c) => c.id) : []));
    function showPerson(who) {
      person.value = who;
      size.value = "big";
    }

    // ---- 停在一条故事线上 ----
    const hot = ref("");
    const lineCard = ref(null); // { about, near }
    let cardTimer = 0;
    function onLine(id, e) {
      if (id === hot.value) return;
      hot.value = id;
      clearTimeout(cardTimer);
      lineCard.value = null;
      if (!id || !e) return;
      const list = e.target.closest?.(".sr-lines .ui-pop")?.getBoundingClientRect();
      const own = e.target.getBoundingClientRect();
      const y = e.clientY ?? own.bottom;
      const near = list ? { left: list.left, right: list.right, y } : { x: e.clientX ?? own.left + 30, y };
      cardTimer = setTimeout(() => (lineCard.value = { about: lineStory(story.value, lines.value.get(id)), near }), CARD_AFTER);
    }
    const countOn = (id) => chaptersOnLine(story.value, id).length;
    function goToLine(id) {
      onLine("", null);
      const first = chaptersOnLine(story.value, id)[0];
      if (first) locate(first.id);
    }

    // ---- 多高 ----
    const height = ref(0);
    const fitHeight = () => (height.value = Math.max(236, Math.min(366, Math.floor((window.innerHeight / uiScale()) * 0.345))));
    fitHeight();
    const onResize = () => requestAnimationFrame(fitHeight); // 等整页缩放先换好
    onMounted(() => {
      fitHeight();
      window.addEventListener("resize", onResize);
    });
    onBeforeUnmount(() => {
      window.removeEventListener("resize", onResize);
      clearTimeout(cardTimer);
      clearTimeout(freshTimer);
    });

    const written = computed(() => story.value.chapters.filter((c) => c.state === "done"));
    // 刚写完的一章：点弹一下
    const fresh = ref("");
    let freshTimer = 0;
    watch(() => written.value.map((c) => c.id), (now, was) => {
      fresh.value = now.find((id) => !was.includes(id)) || "";
      clearTimeout(freshTimer);
      freshTimer = setTimeout(() => (fresh.value = ""), 700);
    });
    const legend = computed(() => legendOf(story.value, props.lines));
    const stats = computed(() => (story.value.stages.length ? STAGE_ROUTE.stats(story.value.stages.length, written.value.filter((c) => c.turning).length, written.value[written.value.length - 1]?.no || 0) : STAGE_ROUTE.onlyStart));
    const canSuggest = computed(() => written.value.length > 0 && !props.finished && !!story.value.last?.canTurn);
    const active = computed(() => (picked.value && picked.value.type !== "stage" ? picked.value.id : ""));

    return {
      size, story, lines, open, about, focus, active, person, marked, fresh, hot, lineCard, height, written, legend, stats, canSuggest, ALL, STAGE_ROUTE, cut,
      show, close, setOpen, locate, showPerson, onLine, countOn, goToLine, ...tipParts(),
      read: (id) => emit("read", id),
    };
  },
  template: `
    <section class="sr ui-root" :aria-label="STAGE_ROUTE.title" @mouseover="tipOver" @mouseleave="tipHide" @pointerdown="tipHide" @keydown.esc="about && (close(), $event.stopPropagation())">
      <header class="sr-bar" :class="{ 'sr-bar--low': size === 'low' }">
        <h2 class="sr-bar__title">{{ STAGE_ROUTE.title }}</h2>
        <StageRouteLow v-if="size === 'low'" :story="story" :lines="lines" :reading="reading || writing" @open="size = 'big'" />
        <template v-else>
          <span class="sr-bar__stats">{{ stats }}</span>
          <template v-if="size === 'big'">
            <button v-if="person" type="button" class="sr-chip sr-chip--on" @click="person = null">{{ STAGE_ROUTE.watching(person.name) }}</button>
            <span v-else class="sr-legend">
              <button v-for="l in legend" :key="l.id" type="button" class="sr-legend__line" :class="{ 'sr-legend__line--on': hot === l.id }" :aria-label="STAGE_ROUTE.lineTip(l.name)"
                      @mousemove="onLine(l.id, $event)" @mouseleave="onLine('', null)" @focus="$event.target.matches(':focus-visible') && onLine(l.id, $event)" @blur="onLine('', null)" @click="goToLine(l.id)"><i :style="{ background: l.color }"></i>{{ cut(l.name, 6) }}</button>
              <StageLineList v-if="lines.size > 3" :lines="[...lines.values()]" :count="countOn" @hover="onLine" @pick="goToLine" />
            </span>
          </template>
          <span class="sr-bar__gap"></span>
          <template v-if="size === 'big' && written.length">
            <button v-if="canSuggest" type="button" class="sr-act" :data-tip="STAGE_ROUTE.suggestTurnTip" @click="$emit('suggest-turn', story.last.id)">{{ STAGE_ROUTE.suggestTurn }}</button>
            <button type="button" class="sr-act" :data-tip="open === ALL ? STAGE_ROUTE.closeAllTip : STAGE_ROUTE.openAllTip" @click="setOpen(open === ALL ? null : ALL)">{{ open === ALL ? STAGE_ROUTE.closeAll : STAGE_ROUTE.openAll }}</button>
          </template>
        </template>
        <span class="sr-sizes" role="radiogroup" :aria-label="STAGE_ROUTE.sizeLabel"><button v-for="s in STAGE_ROUTE.sizes" :key="s.value" type="button" role="radio" :aria-checked="size === s.value" :data-tip="s.tip" @click="size = s.value">{{ s.label }}</button></span>
      </header>
      <div v-if="size === 'big'" class="sr-body" :style="{ height: height + 'px' }">
        <StageRouteMap :story="story" :premise="premise" :lines="lines" :open="open" :focus="focus" :active="active" :hot-line="hot" :marked="marked" :fresh="fresh" :draft="draft"
                       @open="setOpen" @chapter="(id) => show('chapter', id)" @aside="(id, chapterId) => show('aside', id, chapterId)" @stage="(id) => show('stage', id)" @read="read" @next="$emit('next', $event)" @line="onLine" />
        <StageRoutePanel v-if="about" :about="about" :story="story" :lines="lines" :last-seen="route.last_seen || {}"
                         @close="close" @chapter="(id) => show('chapter', id)" @aside="(id, chapterId) => show('aside', id, chapterId)" @person="showPerson" @read="read" @revise="$emit('revise', $event)" @discuss="$emit('discuss', $event)" />
      </div>
      <StageLineCard v-if="lineCard" :about="lineCard.about" :near="lineCard.near" />
      <div v-if="tip.text" :ref="tipPlace" class="sr-tip" role="tooltip" :style="{ left: tip.x + 'px', top: tip.y + 'px', visibility: tip.placed ? 'visible' : 'hidden' }">{{ tip.text }}</div>
    </section>`,
};

function tipParts() {
  const { tip, over, hide, place } = useStageTip();
  return { tip, tipOver: over, tipHide: hide, tipPlace: place };
}
