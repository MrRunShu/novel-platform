import { computed, nextTick, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import RouteMap from "../route/RouteMap.js";
import { cut } from "../route/layout.js";
import { ConfirmDialog, EditInPlace, Glyph, Notice, PageHeader, Popover, StateBlock, refOf, useTask } from "../ui/index.js";
import CardPeek from "./CardPeek.js";
import CardStrip from "./CardStrip.js";
import { CARDS, CELLS, DEMOTE, MAP, NEXT, NONE, VOLUME } from "./labels.js";
import { countCards, currentCard, describeCards, joinRoute, layoutVolume, nextStep } from "./volumeModel.js";
import VolumeCells from "./VolumeCells.js";
import VolumeOverview from "./VolumeOverview.js";
import VolumePremise from "./VolumePremise.js";

const NAME_MOST = 20; // 底条「下一步」里卡名最多几个字

// 卷纲页的内容区，放在 TwoPane 的 main 插槽里：页头、卷纲两句、一排故事卡、下半（整卷路线图或点开的一张卡）、「下一步」。
// 建卡、建卷、删卡用侧栏那份公共的框，这里只发事件；改字和前后挪用 actions（返回 Promise，等新的 volume 传进来才算完成，抛错的 message 给作者看）：
//   saveVolume({ name｜cells: { 格子: 字 } })、renameCard(卡 id, 名字)、moveCard(卡 id, -1｜1)、demote()
// 去故事卡页、线库都发 go，带引用：card:id｜stage:id｜step:id｜line:id
export default {
  components: { CardPeek, CardStrip, ConfirmDialog, EditInPlace, Glyph, Notice, PageHeader, Popover, RouteMap, StateBlock, VolumeCells, VolumeOverview, VolumePremise },
  props: {
    volume: { type: Object, default: null }, // null = 还在取
    error: { type: String, default: "" },
    book: { type: String, default: "" }, // 书名
    actions: { type: Object, required: true },
    draft: { type: String, default: null }, // 正在新建故事卡：打到一半的字；null = 没有
    freshId: { type: [String, Number], default: "" }, // 刚建好的卡
    closable: Boolean,
  },
  emits: ["close", "retry", "quote", "go", "add-card", "add-volume", "remove-card"],
  setup(props, { emit }) {
    const strip = ref(null);
    const map = ref(null);
    const view = ref("map"); // 下半放什么：map 整卷路线图｜card 点开的一张
    const whole = ref(false); // 整卷视图
    const selected = ref(""); // 选中的卡
    const step = ref(""); // 图上点开的那一步
    const merged = ref(false);
    const legend = ref(false);
    const visible = ref([]);
    const { busy, error: notice, run, clear } = useTask();
    const demoting = ref(false);
    const unfolded = ref(false); // 整份卷纲摊开着
    const saveCell = (key, text) => props.actions.saveVolume({ cells: { [key]: text } });

    const cards = computed(() => describeCards(props.volume));
    const counts = computed(() => countCards(cards.value));
    const current = computed(() => currentCard(cards.value));
    const route = computed(() => joinRoute(cards.value));
    const layout = computed(() => layoutVolume(route.value));
    const hasMap = computed(() => route.value.steps.length > 0);
    const shown = computed(() => (!cards.value.length ? "none" : hasMap.value && view.value === "map" ? "map" : "card"));
    const selectedCard = computed(() => cards.value.find((c) => c.id === selected.value) || (shown.value === "card" ? current.value || cards.value[0] : null));
    // 图上点开一步时，亮的是那一步所在的卡
    const activeId = computed(() => (shown.value === "map" && step.value ? route.value.steps.find((s) => s.id === step.value)?.stageId : selectedCard.value?.id) || "");
    const activeCard = computed(() => cards.value.find((c) => c.id === activeId.value) || null);
    const groups = computed(() => cards.value.map((c) => ({ ...c, note: c.premise, steps: c.steps.map((s) => ({ ...s, cardStageId: s.stageId })) })));
    const now = computed(() => route.value.now && { beforeStepId: route.value.now.beforeStepId, label: MAP.now(route.value.now.chapter) });
    const origin = computed(() => ({ sub: MAP.originSub, text: props.volume.opening || cards.value[0]?.premise || "" }));
    const end = computed(() => ({ text: props.volume.ending.text || MAP.noEnding }));
    const crowded = computed(() => cards.value.length > 1 && visible.value.length < cards.value.length);
    const next = computed(() => {
      const { kind, card } = nextStep(cards.value);
      const name = cut(card?.name || card?.label || "", NAME_MOST);
      if (kind === "empty") return { text: NEXT.empty[0], sub: NEXT.empty[1], action: CARDS.add, go: add };
      if (kind === "done") return { text: NEXT.allDone(cards.value.length), sub: NEXT.allDoneSub, action: NEXT.addVolume, go: () => emit("add-volume"), second: NEXT.addNext };
      const go = () => emit("go", refOf("card", card.id));
      if (kind === "push") return { text: NEXT.push(card.no, card.name && name), sub: card.index ? NEXT.pushSub : "", action: NEXT.start, go };
      return { text: NEXT.write(card.no, name), sub: card.lastWritten ? NEXT.wrote(card.lastWritten, card.left) : NEXT.pushed, action: NEXT.open, go };
    });

    // 换了一卷：都从头来（图自己停在正在写的地方）
    watch(() => props.volume?.id, () => {
      view.value = "map";
      whole.value = merged.value = demoting.value = false;
      selected.value = step.value = "";
      clear();
    });

    async function locate(stepId) {
      whole.value = false;
      await nextTick();
      map.value?.locate(stepId);
    }
    function add() {
      merged.value = false;
      emit("add-card");
    }
    function peek(id) {
      selected.value = id;
      step.value = "";
      view.value = "card";
      whole.value = false;
      strip.value?.slideTo(id);
    }
    function focus(id) {
      selected.value = id;
      step.value = "";
      const steps = cards.value.find((c) => c.id === id).steps;
      locate(steps[Math.floor((steps.length - 1) / 2)].id);
      strip.value?.slideTo(id);
    }
    // 点一张卡：图开着先走到那一段，再点同一张才看里面；图关着就换一张看，点已经打开的回到图
    function pick(id) {
      if (merged.value) merged.value = false;
      const card = cards.value.find((c) => c.id === id);
      if (!card.pushed) return peek(id);
      if (shown.value === "map") return activeId.value === id && !step.value ? peek(id) : focus(id);
      if (selectedCard.value?.id === id && hasMap.value) return showMap();
      peek(id);
    }
    function showMap() {
      const card = selectedCard.value;
      view.value = "map";
      if (card?.pushed) nextTick(() => focus(card.id));
    }
    const toggleMap = () => (shown.value === "map" ? peek((activeCard.value || current.value || cards.value[0]).id) : showMap());
    const onZone = (id) => (cards.value.find((c) => c.id === id).pushed ? focus(id) : peek(id));
    async function onWholeStep(id) {
      await locate(id);
      step.value = id;
    }

    async function move(d) {
      const { id } = selectedCard.value;
      selected.value = id;
      await run(() => props.actions.moveCard(id, d));
      strip.value?.slideTo(id);
    }
    const numberOf = (id) => route.value.steps.find((s) => s.id === id)?.no ?? "";
    return {
      strip, map, view, whole, step, merged, legend, visible, busy, notice, clear, demoting, unfolded, saveCell, cards, counts, current, route, layout, hasMap, shown, selectedCard, activeId, activeCard, groups, now, origin, end, crowded, next,
      add, peek, pick, toggleMap, showMap, onZone, onWholeStep, locate, move, numberOf, refOf, CARDS, CELLS, DEMOTE, MAP, NONE, VOLUME, COMMON,
    };
  },
  template: `
    <div class="vp-page">
      <div v-if="!volume" class="ui-card vp-wait"><StateBlock v-if="error" kind="error" :text="error" @retry="$emit('retry')" /><StateBlock v-else kind="loading" /></div>
      <template v-else>
        <div class="vp-top">
          <PageHeader class="vp-head" :crumb="book" :closable="closable" :close-label="VOLUME.close" @close="$emit('close')">
            <template #title><EditInPlace ref="name" class="vp-rename" :keep="refOf('volume', volume.id) + '/name'" :value="volume.name" :label="VOLUME.name" :placeholder="VOLUME.unnamed"
                                          :save="(name) => actions.saveVolume({ name })" :max="40" buttons work><template #view="{ edit }">
              <h1 class="vp-volname" :class="{ 'vp-unnamed': !volume.name }" :title="VOLUME.rename" @dblclick="edit"><span class="ui-one">{{ volume.name || volume.label }}</span>
                <span class="ui-kd ui-kd--s">{{ VOLUME.tag }}</span></h1>
              <button type="button" class="ui-icon vp-pen" :title="VOLUME.rename" :aria-label="VOLUME.rename" @click="edit"><Glyph name="edit" /></button></template></EditInPlace></template>
            <button type="button" class="ui-lk" @click="unfolded = true">{{ CELLS.open }}</button>
            <button v-if="volume.can_demote" type="button" class="ui-lk ui-lk--gray" :title="VOLUME.demoteTip" @click="demoting = true">{{ VOLUME.demote }}</button></PageHeader>
          <div class="vp-progress"><b>{{ VOLUME.states[counts.state] }}</b><span>{{ VOLUME.progress(counts.cards, counts.done, counts.lastChapter) }}</span></div></div>
        <Notice :text="notice" @close="clear" />
        <section class="ui-card vp-upper" data-land>
          <VolumePremise :volume="volume" :save="saveCell" @quote="$emit('quote', $event)" />
          <div class="vp-cardsbar">
            <span class="ui-kick">{{ CARDS.title }}</span><span class="ui-pm vp-count">{{ cards.length ? CARDS.count(counts.cards, counts.done, counts.blank) : CARDS.none }}</span>
            <span v-if="crowded && !merged" class="vp-pager">
              <button v-for="c in cards" :key="c.id" type="button" class="vp-pg" :class="{ 'vp-in': visible.includes(String(c.id)), 'vp-on': c.id === activeId, 'vp-pgblank': !c.pushed }"
                      :title="c.no + ' ' + (c.name || c.premise)" @click="pick(c.id)">{{ c.no }}</button></span>
            <Popover :open="legend" :width="470" :label="COMMON.legend" @close="legend = false">
              <template #trigger><button type="button" class="vp-legendbtn" :class="{ 'vp-on': legend }" :aria-expanded="legend" @click="legend = !legend">{{ COMMON.legend }}</button></template>
              <div class="vp-legend"><b>{{ CARDS.legendCards }}</b>
                <div v-for="(text, key) in CARDS.legendRows" :key="key"><span><i :class="key === 'turn' ? 'vp-star' : 'vp-key vp-key--' + key"></i></span>{{ text }}</div>
                <b>{{ CARDS.legendMap }}</b></div></Popover>
            <span class="ui-sp"></span>
            <button v-if="hasMap" type="button" class="vp-switch" :class="{ 'vp-on': shown === 'map' }" role="switch" :aria-checked="shown === 'map'" :title="CARDS.mapTip" @click="toggleMap"><i></i>{{ COMMON.route }}</button>
            <button v-if="counts.pushed > 1" type="button" class="ui-lk ui-lk--gray ui-lk--s" :title="CARDS.mergeTip" @click="merged = !merged">{{ merged ? COMMON.splitView : COMMON.mergeView }}</button>
            <button type="button" class="ui-lk ui-lk--s" @click="add">{{ CARDS.add }}</button></div>
          <CardStrip ref="strip" :key="volume.id" :groups="groups" :lines="volume.lines" :selected="activeId" :current="current ? current.id : ''" :fresh="freshId" :merged="merged" :ghost="draft"
                     can-add :tip="shown === 'map' ? CARDS.tipMap : CARDS.tipOpen" :step-no="numberOf"
                     @pick="pick" @add="add" @go="$emit('go', $event)" @locate="view = 'map'; locate($event)" @visible="visible = $event" />
        </section>
        <template v-if="shown === 'map'">
          <section v-if="whole" class="ui-card vp-wholecard">
            <div class="vp-wholehead"><span class="ui-kick">{{ COMMON.route }}</span><span class="ui-pm">{{ MAP.meta(route.steps.length, counts.pushed) }}</span><span class="ui-sp"></span>
              <button type="button" class="ui-lk ui-lk--s vp-zoomed" @click="whole = false">{{ MAP.back }}</button></div>
            <VolumeOverview :layout="layout" :steps="route.steps" :zones="route.zones" :lines="volume.lines" :now="now" @step="onWholeStep" @zone="onZone" /></section>
          <RouteMap v-else ref="map" v-model:selected="step" mode="open" class="vp-map" :route-id="String(volume.id)" :steps="route.steps" :zones="route.zones" :lines="volume.lines"
                    :origin="origin" :end="end" :now="now" :active-zone-id="activeId" :meta="MAP.meta(route.steps.length, counts.pushed)" readonly show-empty-zones
                    @update:mode="$event === 'mini' && toggleMap()" @zone="onZone" @go="$emit('go', $event)" @go-edit="$emit('go', refOf('step', $event.stepId))">
            <template #actions>
              <template v-if="activeCard && activeCard.pushed">
                <span class="vp-focus ui-one" :title="activeCard.name">{{ activeCard.no }} {{ activeCard.name || activeCard.label }}</span>
                <button type="button" class="ui-lk ui-lk--s" @click="peek(activeCard.id)">{{ MAP.stages }}</button>
                <button type="button" class="ui-lk ui-lk--gray ui-lk--s" @click="$emit('go', refOf('card', activeCard.id))">{{ MAP.open }}</button></template>
              <button type="button" class="ui-lk ui-lk--gray ui-lk--s" @click="whole = true; step = ''">{{ MAP.whole }}</button></template></RouteMap>
        </template>
        <CardPeek v-else-if="shown === 'card'" :key="selectedCard.id" :card="selectedCard" :previous="cards[selectedCard.index - 1] || null" :last="selectedCard.index === cards.length - 1"
                  :lines="volume.lines" :rename="(name) => actions.renameCard(selectedCard.id, name)" :busy="busy" :closable="hasMap"
                  @go="$emit('go', $event)" @move="move" @remove="$emit('remove-card', { ref: refOf('card', selectedCard.id), name: selectedCard.name || selectedCard.label })" @close="showMap" />
        <section v-else class="ui-card vp-none">
          <svg width="220" height="56" viewBox="0 0 220 56" aria-hidden="true">
            <path d="M14 40h60M82 40c22 0 22-22 44-22h76" fill="none" stroke="var(--ui-dashed)" stroke-width="3" stroke-linecap="round" stroke-dasharray="1 8"></path>
            <circle cx="14" cy="40" r="7" fill="var(--ui-surface)" stroke="var(--ui-deep)" stroke-width="4"></circle></svg>
          <b>{{ NONE.title }}</b><span>{{ NONE.text }}</span></section>
        <div class="vp-foot"><span class="ui-kick">{{ COMMON.nextStep }}</span><span class="vp-nexttext" :title="next.text + next.sub">{{ next.text }}<span>{{ next.sub }}</span></span>
          <button v-if="next.second" type="button" class="ui-b2" @click="add">{{ next.second }}</button><button type="button" class="ui-b1" @click="next.go()">{{ next.action }}</button></div>
        <VolumeCells v-if="unfolded" :volume="volume" :save="saveCell" @close="unfolded = false" />
        <ConfirmDialog v-if="demoting" :title="DEMOTE.title(volume.name || volume.label)" :gone="DEMOTE.gone" :kept="DEMOTE.kept" :note="DEMOTE.note" :action="VOLUME.demote" :work="actions.demote" @done="demoting = false" @cancel="demoting = false" />
      </template>
    </div>`,
};
