import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowReactive, useId, watch } from "vue";
import { ROUTE_REVIEW, STAGE_PANEL, STAGE_ROUTE } from "../labels/stageRoute.js";
import { lineInk, scaleOf } from "../ui/index.js";
import { KIND_KEYS, OTHERS_VIEW, cut } from "./stageStory.js";
import { ALL, LEAST_SEEN, layoutStageRoute, panToSee, shutting } from "./stageLayout.js";

const OPEN_MS = 440; // 撑开、合上走多久
const GLIDE_MS = 420; // 跟着审到的那一章，把图挪过去
const CROWDED = 16; // 合着时两章挨得比这还近，亮着的点就画小一点
const TAP_WAIT = 240; // 等这么久看是不是双击：双击看正文，不能让第一下先把图挪走
const DRAG_FROM = 5; // 拖过这么远才算拖，不然是点
const SKIP_LINES = ".sr-aside, .sr-dot, .sr-turn, .sr-goal"; // 停在这些上面，说的不是底下那条线

// 大图。排布全在 stageLayout.js，这里管：量框、撑开的动画、左右拖和滚、点了什么。
export default {
  props: {
    story: { type: Object, required: true },
    premise: { type: String, default: "" },
    lines: { type: Map, required: true }, // 故事线 id → 线
    open: { type: String, default: null }, // 撑开哪几截，见 stageLayout.js 的 opening
    focus: { type: String, default: "" }, // 点着的那一章：图停在它那里
    active: { type: String, default: "" }, // 旁边那一小块说的是哪一章、哪条插曲
    hotLine: { type: String, default: "" }, // 停在哪条线上：别的线变淡
    marked: { type: Set, required: true }, // 圈出来的章
    fresh: { type: String, default: "" }, // 刚写完的那一章
    draft: { type: Object, default: null },
    light: { type: Object, default: null }, // 审核正亮着的 { whole 整段一起亮, ids }，见 useRouteReview.js
    lead: { type: String, default: "" }, // 跟着审核走时，图该让哪一章看得见；空是不跟
    flags: { type: Map, required: true }, // 章上审核留的记号
    seals: { type: Map, required: true }, // 审过的阶段
    tips: { type: Array, required: true }, // 提议改图的几条
    tipOn: { type: String, default: "" }, // 点着哪一条提议
  },
  emits: ["hand", "review", "tip", "open", "chapter", "aside", "stage", "read", "next", "line"],
  setup(props, { emit }) {
    const box = ref(null);
    const hillId = useId();
    const size = shallowReactive({ width: 0, height: 0 });
    const move = shallowReactive({ prev: props.open, t: 1, from: 0, pan: 0, lead: props.open ? props.lead : "" });
    let raf = 0;
    let glide = 0;
    let tapTimer = 0;

    const map = computed(() => (size.width && size.height ? layoutStageRoute(props.story, { ...size, ...move, open: props.open, focus: props.focus, tips: props.tips }) : null));

    // ---- 撑开、合上 ----
    const still = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let shownAt = 0; // 上一帧图挪到了哪：动画从这里接着走
    watch(map, (m) => m && (shownAt = m.x), { flush: "post" });
    let landOn = ""; // 用键盘撑开、合上以后，焦点落到哪：原来那个按钮已经不在了
    async function land() {
      const target = landOn;
      landOn = "";
      await nextTick();
      if (target) box.value?.querySelector(target)?.focus({ preventScroll: true });
    }
    function run(startedAt) {
      raf = requestAnimationFrame((now) => {
        move.t = Math.min(1, Math.max(0, now - startedAt) / OPEN_MS);
        if (move.t < 1) run(startedAt);
        else land();
      });
    }
    function openSeg(key, e, target) {
      if (!e.detail) landOn = target;
      emit("open", key);
    }
    watch(() => props.open, (now, was) => {
      cancelAnimationFrame(raf);
      letGo();
      Object.assign(move, { prev: was, from: shownAt, pan: 0, lead: props.lead, t: still() ? 1 : 0 });
      if (move.t) land();
      else run(performance.now());
    });
    watch(() => props.focus, () => {
      letGo();
      move.pan = 0;
    });

    // ---- 跟着审核走 ----
    // 正亮着的那一章快出框了才挪；审完回到原来那里。他自己一动图就不再跟，见 StageRoute 的 lead
    let before = null; // 开始跟以前图挪了多少
    function letGo() {
      cancelAnimationFrame(glide);
      before = null;
    }
    function glideTo(pan) {
      cancelAnimationFrame(glide);
      const from = map.value.pan;
      const startedAt = performance.now();
      const step = (now) => {
        const t = Math.min(1, Math.max(0, now - startedAt) / GLIDE_MS);
        move.pan = from + (pan - from) * (1 - Math.pow(1 - t, 3));
        if (t < 1) glide = requestAnimationFrame(step);
      };
      glide = requestAnimationFrame(step);
    }
    watch(() => [props.lead, move.t], ([lead, t], [was]) => {
      if (t < 1 || !map.value) return;
      if (!lead) {
        if (was && before !== null) glideTo(before);
        before = null;
        return;
      }
      const spot = map.value.spots[lead];
      const by = spot && map.value.over ? panToSee(spot.x + map.value.x, size.width) : 0;
      if (!by) return;
      before ??= map.value.pan;
      glideTo(map.value.pan + by);
    }, { flush: "post" });

    // ---- 量框 ----
    const measure = () => box.value && Object.assign(size, { width: box.value.clientWidth, height: box.value.clientHeight });
    const watcher = new ResizeObserver(measure);
    onMounted(() => {
      measure();
      watcher.observe(box.value);
    });
    onBeforeUnmount(() => {
      watcher.disconnect();
      cancelAnimationFrame(raf);
      cancelAnimationFrame(glide);
      clearTimeout(tapTimer);
    });

    // ---- 左右挪 ----
    function pan(by) {
      if (!map.value.over || map.value.moving) return;
      letGo();
      emit("hand");
      move.pan = map.value.pan + by; // 从收进边界以后的数接着加，不然到头了还得空拖回来
    }
    function onWheel(e) {
      const by = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.shiftKey ? e.deltaY : 0;
      if (!by) return;
      e.preventDefault();
      pan(-by);
    }
    let drag = null;
    const dragging = ref(false);
    function onDown(e) {
      dragging.value = false;
      if (e.button === 0 && map.value?.over) drag = { x: e.clientX, pan: map.value.pan, scale: scaleOf(box.value) };
    }
    function onDrag(e) {
      if (!drag) return onHover(e);
      if (!e.buttons) return onUp();
      const by = (e.clientX - drag.x) / drag.scale;
      if (!dragging.value && Math.abs(by) < DRAG_FROM) return;
      if (!dragging.value) {
        box.value.setPointerCapture(e.pointerId);
        letGo();
        emit("hand");
      }
      dragging.value = true;
      move.pan = drag.pan + by;
    }
    function onUp() {
      drag = null;
      setTimeout(() => (dragging.value = false)); // 等补的那次点击过去
    }
    // 拖完松手时浏览器还会补一次点击，不能当成点了东西
    function onClickCapture(e) {
      if (!dragging.value) return;
      e.stopPropagation();
      e.preventDefault();
    }

    // ---- 键盘 ----
    // 左右方向键在图上的点之间走；走到框外面的，把图挪过去
    function onKey(e) {
      const to = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
      if (!to) return;
      const all = [...box.value.querySelectorAll("[data-walk]")].filter((x) => x.checkVisibility({ visibilityProperty: true })).sort((a, b) => a.offsetLeft - b.offsetLeft);
      const at = all.indexOf(document.activeElement);
      const next = at < 0 ? all[0] : all[at + to];
      if (!next) return;
      e.preventDefault();
      next.focus({ preventScroll: true });
    }
    async function onFocusIn(e) {
      box.value.scrollLeft = 0; // 浏览器会自己滚这个框去露出按钮，图就错位了；挪图只走 pan
      if (!e.target.closest(".sr-map__in") || !e.target.matches(":focus-visible")) return;
      const k = scaleOf(box.value);
      const frame = box.value.getBoundingClientRect();
      const target = e.target.getBoundingClientRect();
      const middle = ((target.left + target.right) / 2 - frame.left) / k;
      if (target.width / k < size.width && (middle < 40 || middle > size.width - 40)) pan(size.width / 2 - middle);
      await nextTick();
      if (box.value) box.value.scrollLeft = 0;
    }

    // ---- 点和停 ----
    function onChapter(chapter, e) {
      clearTimeout(tapTimer);
      if (chapter.state !== "done" || e.detail >= 2) return emit("read", chapter.id);
      if (!e.detail) return emit("chapter", chapter.id); // 键盘按的，不用等双击
      tapTimer = setTimeout(() => emit("chapter", chapter.id), TAP_WAIT);
    }
    function onHover(e) {
      const top = e.target;
      const under = top.closest(SKIP_LINES) ? null : document.elementsFromPoint(e.clientX, e.clientY).find((x) => x.dataset?.line);
      emit("line", under?.dataset.line || "", e);
    }

    // ---- 每样东西怎么写 ----
    const px = (n) => n.toFixed(1) + "px";
    // 半隐的时候不能点；全隐的时候连焦点也不给
    const fade = (v) => (v >= 0.99 ? null : { opacity: v.toFixed(2), pointerEvents: v < 0.5 ? "none" : null, visibility: v < 0.03 ? "hidden" : null });
    const at = (o, v = 1) => [{ left: px(o.x), top: px(o.y) }, fade(v)];
    const color = (id) => props.lines.get(id)?.color;
    const kind = (name) => "sr-k--" + (KIND_KEYS[name] || "daily");
    // 审核在章上留的记号，说明里也写一句
    const flagWords = ({ id }) => {
      const { fixed = 0, waiting = 0 } = props.flags.get(id) || {};
      return [fixed && ROUTE_REVIEW.fixedTip, waiting && ROUTE_REVIEW.waitingTip(waiting)].filter(Boolean).map((x) => `。${x}`).join("");
    };
    const dotTip = (c) => STAGE_ROUTE.chapterTip[c.state](c.no, c.title) + flagWords(c);
    const FLAG_AT = { dot: [10, -9], turn: [17, -13] }; // 记号挂在右上角
    const flags = computed(() => [...map.value.dots.map((d) => ({ ...d, kind: "dot" })), ...map.value.turns.map((d) => ({ ...d, kind: "turn", fade: 1 }))].flatMap((d) => {
      const flag = props.flags.get(d.chapter.id);
      const [dx, dy] = FLAG_AT[d.kind];
      return flag ? [{ id: d.chapter.id, x: d.x + dx, y: d.y + dy, fade: d.fade, waiting: flag.waiting > 0, fresh: flag.fresh }] : [];
    }));
    // 合着的一截上只留一点颜色
    const specks = computed(() => map.value.segs.filter((g) => g.u <= 0.5).flatMap((g) => g.chapters.filter((c) => !c.turning && props.flags.has(c.id)).map((c) => ({ id: c.id, ...map.value.spots[c.id], waiting: props.flags.get(c.id).waiting > 0 }))));
    // 亮着的几章：撑开的一章一圈，合着的只亮那个点
    const glows = computed(() => {
      if (!props.light) return [];
      const { segs, spots } = map.value;
      return segs.flatMap((g) => g.chapters.filter((c) => props.light.ids.includes(c.id)).map((c) => {
        const wide = g.u > 0.5;
        const size = c.turning && c.state !== "empty" ? 50 : wide ? 32 : props.light.whole && g.width / (g.chapters.length + 1) < CROWDED ? 8 : 14;
        return { id: c.id, no: c.no, ...spots[c.id], size, shut: !wide, turning: size === 50 };
      }));
    });
    const lit = computed(() => new Set(props.light?.ids));
    // 整段一起亮的时候，一道光从这一段上面扫过去
    const sweep = computed(() => {
      if (!props.light?.whole || !glows.value.length || map.value.moving) return null;
      const from = Math.max(map.value.left, glows.value[0].x - 50);
      const to = Math.min(map.value.right, glows.value.at(-1).x + 50);
      return to - from > 160 ? { from, width: to - from } : null;
    });
    const asideTip = (q, c) => {
      const line = props.lines.get(q.lineId);
      return STAGE_ROUTE.asideTip(q.kinds.join("、") || STAGE_ROUTE.aside, q.kinds.includes(OTHERS_VIEW) ? q.viewpoint : "", q.text, c.no, line?.name);
    };
    const startText = computed(() => (props.premise ? cut(props.premise.split("。")[0], 24) : STAGE_ROUTE.noPremise));
    const seedling = computed(() => ({
      name: props.draft?.kind === "stage" && props.draft.name ? `${STAGE_ROUTE.circled(1)} ${props.draft.name}` : STAGE_ROUTE.firstStage,
      sub: props.draft?.kind === "stage" ? STAGE_ROUTE.settling : STAGE_ROUTE.notSettled,
    }));
    return {
      box, map, size, hillId, dragging, startText, seedling, flags, specks, glows, lit, sweep, flagWords, shutting, LEAST_SEEN, ROUTE_REVIEW, STAGE_PANEL, STAGE_ROUTE, ALL,
      pan, openSeg, onWheel, onDown, onDrag, onUp, onClickCapture, onKey, onFocusIn, onChapter,
      px, at, fade, color, kind, dotTip, asideTip, cut, lineInk,
    };
  },
  template: `
    <div ref="box" class="sr-map" :class="{ 'sr-map--wide': map && map.over, 'sr-map--drag': dragging }" role="group" :aria-label="STAGE_ROUTE.title"
         @wheel="onWheel" @pointerdown="onDown" @pointermove="onDrag" @pointerup="onUp" @pointercancel="onUp" @pointerleave="$emit('line', '', null)"
         @click.capture="onClickCapture" @keydown="onKey" @focusin="onFocusIn">
      <template v-if="map">
      <div v-if="!story.stages.length" class="sr-map__in" :style="{ width: size.width + 'px' }">
        <svg class="sr-roads" :width="size.width" :height="size.height" aria-hidden="true"><path class="sr-road sr-road--first" :d="'M' + map.start.x + ',' + map.start.y + ' h40'" /></svg>
        <div class="sr-end sr-end--start" :style="at(map.start)"><i></i><em><s>{{ STAGE_ROUTE.start }}</s><span class="ui-serif">{{ startText }}</span></em></div>
        <button type="button" class="sr-first" data-walk :style="{ left: px(map.start.x + 40), top: px(map.start.y - 46) }" @click="$emit('next', { kind: 'stage', chapterId: '' })"><b class="ui-serif">{{ seedling.name }}</b><span>{{ seedling.sub }}</span></button>
      </div>
      <div v-else class="sr-map__in" :class="{ 'sr-map__in--moving': map.moving || dragging }" :style="{ width: px(map.width + 400), transform: 'translateX(' + px(map.x) + ')' }">
        <svg class="sr-roads" :width="map.width + 400" :height="size.height" aria-hidden="true">
          <template v-for="(r, i) in map.roads" :key="i">
            <path :d="r.d" class="sr-road" :class="{ 'sr-road--todo': !r.done, 'sr-road--line': color(r.lineId), 'sr-road--dim': hotLine && r.lineId !== hotLine }" :style="{ stroke: color(r.lineId) }" :data-line="color(r.lineId) ? r.lineId : null" />
            <path v-if="color(r.lineId)" :d="r.d" class="sr-road sr-road--hit" :data-line="r.lineId" />
          </template>
          <template v-for="e in map.ends" :key="e.stage.id"><path v-if="e.road" class="sr-road" :class="{ 'sr-road--todo': !e.done }" :d="'M' + e.road.from + ',' + e.y + ' L' + e.x + ',' + e.y" /></template>
          <path v-for="s in map.tips.stems" :key="'ts' + s.id" class="sr-tipstem" :d="s.d" :opacity="s.fade.toFixed(2)" />
          <template v-for="d in map.tips.dots" :key="'td' + d.id"><path v-if="d.to" class="sr-tipspan" :d="'M' + d.x + ',' + d.y + ' L' + d.to + ',' + d.y" :opacity="d.fade.toFixed(2)" /><circle v-else class="sr-tipdot" :cx="d.x" :cy="d.y" r="5" :opacity="d.fade.toFixed(2)" /></template>
          <template v-for="p in specks" :key="'sp' + p.id"><rect v-if="p.waiting" class="sr-speck sr-speck--wait" :x="p.x - 4" :y="p.y - 13" width="8" height="8" rx="1.5" /><circle v-else class="sr-speck" :cx="p.x" :cy="p.y - 9" r="3.5" /></template>
        </svg>

        <template v-for="z in map.zones" :key="z.stage.id">
          <div class="sr-zone" :class="{ 'sr-zone--alt': z.alt }" :style="{ left: px(z.x), width: px(z.width) }"></div>
          <div class="sr-rule" :class="{ 'sr-rule--alt': z.alt }" :style="{ left: px(z.x), width: px(z.width), paddingLeft: px(z.indent) }">
            <button type="button" class="sr-rule__open" :data-tip="STAGE_ROUTE.stageTip" :aria-label="STAGE_ROUTE.stageLabel(z.stage.no, z.stage.name)" @click="$emit('stage', z.stage.id)"><span class="sr-no">{{ z.stage.no }}</span><span class="sr-rule__name ui-serif">{{ z.stage.name || STAGE_PANEL.noName }}</span><span v-if="z.range" class="sr-rule__sub">{{ STAGE_ROUTE.span(...z.range) }}</span></button>
            <button v-if="seals.has(z.stage.id)" type="button" class="sr-seal" :data-tip="ROUTE_REVIEW.passedTip" :aria-label="ROUTE_REVIEW.passedTip" @click="$emit('review', seals.get(z.stage.id))">✓<template v-if="!z.brief"> {{ ROUTE_REVIEW.passed }}</template></button></div>
        </template>

        <template v-for="g in map.segs" :key="g.key">
          <button v-if="!g.open && !map.moving" type="button" class="sr-hit" data-walk :data-seg="g.key" :data-word="STAGE_ROUTE.unfold" :aria-label="STAGE_ROUTE.unfoldLabel(story.stages.find((s) => s.id === g.stageId).name, g.chapters.length ? [g.chapters[0].no, g.chapters[g.chapters.length - 1].no] : null)"
                  :style="{ left: px(g.from + 2), width: px(Math.max(0, g.width - 4)) }" @click="openSeg(g.key, $event, g.chapters.length ? '[data-chapter=\\'' + g.chapters[0].id + '\\']' : '.sr-dot--next')"></button>
          <button v-if="g.open && g.seen > LEAST_SEEN && !map.moving && open !== ALL" type="button" class="sr-close" :style="{ left: px(Math.min(g.to, map.right) - 58) }" @click="openSeg(shutting(open, g.key), $event, '[data-seg=\\'' + g.key + '\\']')">{{ STAGE_ROUTE.close }}</button>
        </template>
        <div v-for="m in map.meta" :key="'m' + m.key" class="sr-range" :style="[{ left: px(m.x), width: px(m.width) }, fade(m.fade)]">{{ STAGE_ROUTE.range(m.range, m.pending && !!m.range) }}</div>
        <div v-for="g in map.goals" :key="'g' + g.key" class="sr-aim" :style="[{ left: px(g.x), width: px(g.width) }, fade(g.fade)]"><b>{{ STAGE_ROUTE.goal }}</b><span class="ui-serif">{{ g.stage.goal }}</span><i></i></div>

        <svg v-for="h in map.hills" :key="'h' + h.key" class="sr-hill" :style="{ left: px(h.x), width: px(h.width), height: size.height + 'px', opacity: h.fade.toFixed(2) }" aria-hidden="true">
          <defs><linearGradient :id="hillId + h.key" x1="0" y1="0" x2="0" y2="1"><stop class="sr-hill__top" offset="0.25" /><stop class="sr-hill__foot" offset="1" /></linearGradient></defs>
          <path :transform="'translate(' + (-h.x).toFixed(1) + ',0)'" :d="h.d" :fill="'url(#' + hillId + h.key + ')'" /></svg>
        <div v-if="sweep" class="sr-sweep" :style="{ left: px(sweep.from), width: px(sweep.width), '--sr-far': px(sweep.width) }"><i></i></div>
        <Transition name="sr-lit"><div v-if="light?.whole" class="sr-glows"><i v-for="d in glows" :key="d.id" class="sr-glow" :class="{ 'sr-glow--shut': d.shut }" :style="{ left: px(d.x), top: px(d.y), width: px(d.size), height: px(d.size) }"></i></div></Transition>
        <TransitionGroup v-if="!light?.whole" name="sr-lit"><i v-for="d in glows" :key="'one' + d.id" class="sr-glow sr-glow--one" :class="{ 'sr-glow--shut': d.shut }" :style="{ left: px(d.x), top: px(d.y), width: px(d.size), height: px(d.size) }"><b></b></i></TransitionGroup>
        <div class="sr-end sr-end--start" :style="at(map.start)"><i></i><em :style="fade(map.start.fade)"><s>{{ STAGE_ROUTE.start }}</s><span class="ui-serif">{{ startText }}</span></em></div>

        <template v-for="d in map.turns" :key="d.chapter.id">
          <div class="sr-fold" :style="{ left: px(d.x) }"></div>
          <button type="button" class="sr-turn" data-walk :class="[d.chapter.state === 'done' ? 'sr-turn--done' : 'sr-turn--now', { 'sr-turn--on': active === d.chapter.id }]" :data-chapter="d.chapter.id" :aria-label="STAGE_ROUTE.turnOf(d.chapter.no) + '：' + d.chapter.title + flagWords(d.chapter)" :style="at(d)" @click="onChapter(d.chapter, $event)"></button>
          <div class="sr-card" :style="{ left: px(d.cardX), top: px(d.cardY) }"><s>{{ STAGE_ROUTE.turn }} · {{ STAGE_ROUTE.chapter(d.chapter.no) }}{{ d.chapter.state === 'done' ? '' : ' · ' + STAGE_ROUTE[d.chapter.state] }}</s><b class="ui-serif">{{ d.chapter.title }}</b><span v-if="d.chapter.state === 'done' && d.chapter.choice">{{ STAGE_ROUTE.chose }}<u>{{ cut(d.chapter.choice, 9) }}</u></span></div>
          <div class="sr-turn__no" :style="[{ left: px(d.x), top: px(d.y - 44) }, fade(d.fade)]">{{ d.narrow ? STAGE_ROUTE.chapter(d.chapter.no) : STAGE_ROUTE.turnOf(d.chapter.no) }}</div>
        </template>

        <template v-for="d in map.dots" :key="d.chapter.id">
          <button type="button" class="sr-dot" data-walk :class="['sr-dot--' + d.chapter.state, { 'sr-dot--on': active === d.chapter.id || focus === d.chapter.id, 'sr-dot--pulse': focus === d.chapter.id, 'sr-dot--pop': fresh === d.chapter.id, 'sr-dot--mark': marked.has(d.chapter.id), 'sr-dot--lit': lit.has(d.chapter.id) }]"
                  :data-chapter="d.chapter.id" :data-tip="dotTip(d.chapter)" :aria-label="dotTip(d.chapter)" :style="at(d, d.fade)" @click="onChapter(d.chapter, $event)">{{ d.chapter.no }}</button>
          <div v-if="d.chapter.state === 'writing' || d.chapter.state === 'broken'" class="sr-note sr-note--now" :style="at({ x: d.x, y: d.y - 36 }, d.fade)">{{ STAGE_ROUTE[d.chapter.state] }}</div>
          <div v-else-if="d.chapter.state === 'empty'" class="sr-note sr-note--empty" :style="at({ x: d.x, y: d.y - 30 }, d.fade)">{{ d.chapter.title ? cut(d.chapter.title, 7) : STAGE_ROUTE.undecided }}</div>
        </template>
        <i v-for="d in glows.filter((x) => x.turning && !light.whole)" :key="'tl' + d.id" class="sr-dot sr-dot--lit sr-dot--over" :style="at(d)" aria-hidden="true">{{ d.no }}</i>
        <i v-for="f in flags" :key="'f' + f.id" class="sr-flag" :class="{ 'sr-flag--wait': f.waiting, 'sr-flag--fresh': f.fresh }" :style="at(f, f.fade)" aria-hidden="true">{{ f.waiting ? '!' : '✓' }}</i>
        <div v-for="t in map.titles" :key="'t' + t.id" class="sr-title ui-serif" :style="at(t, t.fade)">{{ t.text }}</div>
        <template v-if="hotLine || marked.size">
          <template v-for="g in map.segs" :key="'n' + g.key"><template v-if="g.u <= 0.5"><template v-for="c in g.chapters" :key="c.id">
            <i v-if="hotLine && c.lineId === hotLine && c.state === 'done'" class="sr-pin" :style="[{ background: color(hotLine), left: px(map.spots[c.id].x), top: px(map.spots[c.id].y - 16) }]">{{ c.no }}</i>
            <i v-else-if="marked.has(c.id)" class="sr-pin" :style="[{ left: px(map.spots[c.id].x), top: px(map.spots[c.id].y - 15) }]">{{ c.no }}</i>
          </template></template></template>
        </template>

        <template v-for="a in map.asides" :key="a.aside.id">
          <div v-if="a.stem" class="sr-stem" :class="kind(a.aside.kinds[0])" :style="[{ left: px(a.x), top: px(a.stem.y), height: px(a.stem.height) }, fade(a.stemFade)]"></div>
          <button type="button" class="sr-aside ui-serif" :class="[kind(a.aside.kinds[0]), { 'sr-aside--away': a.aside.kinds[0] === '他人视角', 'sr-aside--on': active === a.aside.id }]" :data-tip="asideTip(a.aside, a.chapter)" :aria-label="asideTip(a.aside, a.chapter)"
                  :style="[at(a, a.fade), { maxWidth: (a.half * 2 + 2).toFixed(0) + 'px' }]" @click="$emit('aside', a.aside.id, a.chapter.id)">
            <u><em v-for="(w, i) in a.words" :key="w" :class="kind(a.aside.kinds[i])"><i class="sr-mk"></i>{{ w }}</em><template v-if="a.plants">{{ STAGE_ROUTE.plants }}</template></u>
            <span :style="color(a.aside.lineId) ? { borderBottom: '2px solid ' + color(a.aside.lineId) } : null">{{ a.text }}</span></button>
        </template>
        <button v-for="m in map.more" :key="'x' + m.chapter.id" type="button" class="sr-aside sr-aside--more" :data-tip="STAGE_ROUTE.moreAsides(m.n)" :aria-label="STAGE_ROUTE.moreAsides(m.n)" :style="at(m, m.fade)" @click="$emit('chapter', m.chapter.id)"><span>+{{ m.n }}</span></button>

        <component :is="p.op === 'add' ? 'button' : 'i'" v-for="p in map.tips.shapes" :key="'tp' + p.id" :type="p.op === 'add' ? 'button' : null" class="sr-tipshape" :class="'sr-tipshape--' + p.op" :tabindex="p.op === 'add' ? -1 : null" aria-hidden="true"
                   :style="[{ left: px(p.x), top: px(p.y), width: px(p.width), height: px(p.height) }, fade(p.fade)]" @click="p.op === 'add' && $emit('tip', p.id)">{{ p.op === 'add' ? '＋' : '' }}</component>
        <button v-for="p in map.tips.labels" :key="'tb' + p.id" type="button" class="sr-tipmark" data-walk :class="{ 'sr-tipmark--short': p.short, 'sr-tipmark--on': tipOn === p.id }" :data-proposal="p.id" :data-tip="ROUTE_REVIEW.tipTip(p.text)" :aria-label="ROUTE_REVIEW.tipTip(p.text)"
                :style="at(p, p.fade)" @click="$emit('tip', p.id)"><template v-if="p.short">{{ p.short }}</template><template v-else><b>{{ ROUTE_REVIEW.propose }}</b>{{ p.text }}</template></button>

        <template v-if="map.suggestion">
          <button type="button" class="sr-turn sr-turn--maybe" data-walk :data-tip="STAGE_ROUTE.suggestedTip(map.suggestion.text)" :aria-label="STAGE_ROUTE.suggestedTip(map.suggestion.text)" :style="at(map.suggestion)" @click="$emit('stage', map.suggestion.stageId)"></button>
          <div class="sr-note sr-note--turn" :style="at({ x: map.suggestion.x, y: map.suggestion.y + 22 })">{{ STAGE_ROUTE.suggested }}</div>
        </template>
        <template v-if="map.next">
          <template v-if="map.next.turning"><div class="sr-fold" :style="{ left: px(map.next.x) }"></div>
            <button type="button" class="sr-turn sr-turn--now" data-walk :data-tip="STAGE_ROUTE.nextTurnTip(map.next.no)" :aria-label="STAGE_ROUTE.nextTurnTip(map.next.no)" :style="at(map.next, map.next.fade)" @click="$emit('next', { kind: 'chapter', chapterId: map.next.chapterId })"></button>
            <div class="sr-note sr-note--turn sr-note--strong" :style="at({ x: map.next.x, y: map.next.y - 44 }, map.next.fade)">{{ STAGE_ROUTE.turnOf(map.next.no) }}</div></template>
          <template v-else><button type="button" class="sr-dot sr-dot--next" data-walk :data-tip="STAGE_ROUTE.nextTip(map.next.no)" :aria-label="STAGE_ROUTE.nextTip(map.next.no)" :style="at(map.next, map.next.fade)" @click="$emit('next', { kind: 'chapter', chapterId: map.next.chapterId })">{{ map.next.no }}</button>
            <div class="sr-note" :style="at({ x: map.next.x, y: map.next.y - 34 }, map.next.fade)">{{ map.next.text || STAGE_ROUTE.next }}</div></template>
        </template>

        <div v-for="e in map.ends" :key="'e' + e.stage.id" class="sr-end" :class="[{ 'sr-end--todo': !e.done }, e.side && 'sr-end--' + e.side]" :style="at(e)"><i></i>
          <em :style="fade(e.fade)"><s>{{ STAGE_ROUTE.end(e.stage.no) }}</s><span v-if="(e.stage.ending || !e.done) && !e.bare" class="ui-serif" :style="{ maxWidth: e.most && e.most < 130 ? px(e.most) : null }">{{ e.stage.ending || STAGE_ROUTE.noEnding }}</span></em></div>
        <button v-if="map.plus" type="button" class="sr-plus" data-walk :data-tip="STAGE_ROUTE.nextStage" :aria-label="STAGE_ROUTE.nextStage" :style="at(map.plus)" @click="$emit('next', { kind: 'stage', chapterId: '' })">+</button>
      </div>
      <template v-if="map.over && !map.moving">
        <template v-if="map.x < -1"><i class="sr-dim sr-dim--l"></i><button type="button" class="sr-nav sr-nav--l" :data-tip="STAGE_ROUTE.earlier" :aria-label="STAGE_ROUTE.earlier" @click="pan(size.width * 0.6)"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 3 5 8l5 5"/></svg></button></template>
        <template v-if="map.canRight"><i class="sr-dim sr-dim--r"></i><button type="button" class="sr-nav sr-nav--r" :data-tip="STAGE_ROUTE.later" :aria-label="STAGE_ROUTE.later" @click="pan(-size.width * 0.6)"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg></button></template>
      </template>
      </template>
    </div>`,
};
