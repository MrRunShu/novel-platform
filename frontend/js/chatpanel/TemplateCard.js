import { computed } from "vue";
import { TEMPLATES } from "../worldtemplates/labels.js";
import { CARD, TEMPLATE } from "./labels.js";
import { usePanel } from "./panelContext.js";

const MOST = 6; // 一次最多列几份
const MOST_GROUPS = 12;

// 「想写什么样的世界？」：先挑大类，再列这一类的几份，点开一份才问用不用。
// 看到哪了记在 shelf 里，和世界观页的模板库是同一个，两边一起变。
// 回答：用这一份 { key: "yes", picks: [模板 id] }｜不用模板 { key: "no" }。预览不算回答，去左边看。
export default {
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props) {
    const { shelf, go } = usePanel();
    const ask = computed(() => {
      const n = shelf.listed.length;
      if (!shelf.all.length) return TEMPLATE.empty;
      if (shelf.hits) return n ? TEMPLATE.found(shelf.at.q.trim(), n) : `${TEMPLATES.notFound(shelf.at.q.trim())}。${TEMPLATE.notFoundText}`;
      return shelf.group ? TEMPLATE.inGroup(shelf.group.name, n) : TEMPLATE.groups;
    });
    const rest = computed(() => (shelf.hits || shelf.group ? shelf.listed.length - MOST : shelf.groups.length - MOST_GROUPS));
    // 这一类只有一份就不再问一次
    function openGroup(g) {
      shelf.open(g.id);
      if (g.items.length === 1) shelf.look(g.items[0].id);
    }
    function find(e) {
      if (e?.isComposing || !props.draft.own.trim()) return;
      shelf.find(props.draft.own.trim());
      props.draft.own = "";
    }
    return { shelf, go, ask, rest, openGroup, find, MOST, MOST_GROUPS, CARD, TEMPLATE, TEMPLATES };
  },
  template: `
    <div v-if="shelf.picked" class="ch-leaf__body">
      <div class="ch-leaf__title ch-leaf__title--work">{{ shelf.picked.name }}</div>
      <div class="ch-leaf__text">{{ shelf.picked.one }}{{ shelf.picked.about.differs }}</div>
      <button type="button" class="ch-opt" :disabled="busy" @click="$emit('answer', { key: 'yes', picks: [shelf.picked.id] })"><span>{{ TEMPLATE.use }}</span><span class="ch-opt__effect">{{ TEMPLATES.useTip }}</span></button>
      <button type="button" class="ch-opt" :disabled="busy" @click="go('template:' + shelf.picked.id)"><span>{{ TEMPLATES.preview }}</span><span class="ch-opt__effect">{{ TEMPLATES.previewTip }}</span></button>
      <div class="ch-back"><button v-if="shelf.listed.length > 1" type="button" class="ui-lk ui-lk--s" @click="shelf.look('')">{{ TEMPLATE.backToList }}</button>
        <button type="button" class="ui-lk ui-lk--s" @click="shelf.open()">{{ TEMPLATE.backToGroups }}</button></div>
    </div>
    <div v-else class="ch-leaf__body">
      <div class="ch-leaf__text">{{ ask }}</div>
      <template v-if="shelf.hits || shelf.group">
        <button v-for="t in shelf.listed.slice(0, MOST)" :key="t.id" type="button" class="ch-opt" @click="shelf.look(t.id)"><span>{{ t.name }}</span><span class="ch-opt__effect">{{ t.one }}</span></button>
      </template>
      <div v-else class="ch-groups"><button v-for="g in shelf.groups.slice(0, MOST_GROUPS)" :key="g.id" type="button" class="ch-opt" :title="g.name" @click="openGroup(g)"><span class="ui-one">{{ g.name }}</span><span class="ch-opt__effect">{{ TEMPLATES.count(g.items.length) }}</span></button></div>
      <div v-if="rest > 0 || shelf.hits || shelf.group" class="ch-back"><button v-if="rest > 0" type="button" class="ui-lk ui-lk--s" @click="go('template:')">{{ shelf.hits || shelf.group ? TEMPLATE.more(rest) : TEMPLATE.moreGroups(rest) }}</button>
        <button v-if="shelf.hits || shelf.group" type="button" class="ui-lk ui-lk--s" @click="shelf.open()">{{ TEMPLATE.backToGroups }}</button></div>
      <template v-if="!shelf.hits && !shelf.group">
        <button type="button" class="ch-opt" :disabled="busy" @click="$emit('answer', { key: 'no' })">{{ TEMPLATES.blank }}</button>
        <div v-if="shelf.all.length" class="ch-fill"><input v-model="draft.own" type="text" class="ui-in" :placeholder="TEMPLATES.search" :aria-label="TEMPLATES.search" @keydown.enter="find">
          <button type="button" class="ui-b1" :disabled="!draft.own.trim()" @click="find()">{{ TEMPLATE.find }}</button></div></template>
    </div>`,
};
