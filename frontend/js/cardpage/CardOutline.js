import { computed, ref } from "vue";
import { COMMON } from "../labels/base.js";
import { Capsule, EditInPlace, Glyph, Popover, useTask } from "../ui/index.js";
import { OUTLINE } from "./labels.js";

const PAGE = 8; // 挑设定的小窗一次列几条

// 卡纲：一段话，默认两行，「展开卡纲」原地撑开看全文和相关设定。
// 改卡纲是 save(新文字) => Promise，加一条设定走 perform；引用、升级、去看设定（go，带引用）只把意图交出去。
export default {
  components: { Capsule, EditInPlace, Glyph, Popover },
  props: {
    card: { type: Object, required: true }, // { id, premise, settings: [{ ref, head, name }], canPromote, phase }
    expanded: Boolean,
    settingOptions: { type: Array, default: () => [] }, // 能挑的世界观条目：[{ ref, head, name }]
    save: { type: Function, required: true },
    perform: { type: Function, required: true },
  },
  emits: ["update:expanded", "promote", "quote", "go"],
  setup(props) {
    const { busy, error, run } = useTask();
    const picking = ref(false);
    const query = ref("");
    const text = computed(() => (props.card.premise || "").trim());
    const emptyText = computed(() => (props.card.phase === "pushing" ? OUTLINE.emptyPushing : OUTLINE.emptyBlank));
    const found = computed(() => {
      const have = new Set((props.card.settings || []).map((s) => s.ref));
      const words = query.value.trim().split(/\s+/).filter(Boolean);
      return props.settingOptions.filter((o) => !have.has(o.ref) && words.every((w) => (o.head + " " + o.name).includes(w)));
    });
    async function add(ref) {
      if (!(await run(() => props.perform({ type: "add-setting", ref })))) return;
      picking.value = false;
      query.value = "";
    }
    return { picking, query, text, emptyText, found, busy, error, add, PAGE, COMMON, OUTLINE };
  },
  template: `
    <div class="cp-outline">
      <div class="cp-outline__head">
        <span class="ui-kick">{{ OUTLINE.title }}</span><span class="ui-sp"></span>
        <button v-if="card.canPromote" type="button" class="ui-lk ui-lk--gray ui-lk--s" @click="$emit('promote')">{{ OUTLINE.promote }}</button>
        <button v-if="text" type="button" class="ui-lk ui-lk--gray ui-lk--s" :aria-expanded="expanded" @click="$emit('update:expanded', !expanded)">
          {{ expanded ? OUTLINE.collapse : OUTLINE.expand }}<Glyph name="down" :class="{ 'cp-flip': expanded }" /></button>
      </div>
      <EditInPlace class="cp-outline__edit" :keep="'card:' + card.id + '/premise'" :value="card.premise || ''" :label="OUTLINE.title" :save="save" multiline buttons work><template #view="{ edit }"><div class="cp-hover">
        <div v-if="text" class="cp-outline__text" :class="{ 'cp-outline__text--all': expanded }">{{ text }}</div>
        <div v-else class="cp-outline__text cp-outline__text--empty">{{ emptyText }}</div>
        <span class="cp-caps">
          <button v-if="text" type="button" class="cp-cap" data-needs="chat" @click="$emit('quote')"><i>{{ COMMON.quote }}</i></button>
          <button type="button" class="cp-cap" @click="edit"><i>{{ COMMON.edit }}</i></button>
        </span>
      </div></template></EditInPlace>
      <div v-if="expanded" class="cp-outline__sets">
        <span class="cp-lab">{{ OUTLINE.settings }}</span>
        <Capsule v-for="s in card.settings || []" :key="s.ref" :head="s.head" :name="s.name" @click="$emit('go', s.ref)" />
        <span v-if="!(card.settings || []).length" class="cp-lab">{{ OUTLINE.noSettings }}</span>
        <Popover data-needs="stage" :open="picking" :width="260" menu :label="OUTLINE.addSetting" @close="picking = false">
          <template #trigger><button type="button" class="ui-lk ui-lk--gray ui-lk--s" :aria-label="OUTLINE.addSetting" :title="OUTLINE.addSetting" :aria-expanded="picking" @click="picking = !picking">＋</button></template>
          <input v-model="query" class="ui-in ui-in--s" type="search" :aria-label="OUTLINE.searchSetting" :placeholder="OUTLINE.searchSetting">
          <div class="cp-outline__options" data-scroll="list">
            <button v-for="o in found.slice(0, PAGE)" :key="o.ref" type="button" class="ui-row" :disabled="busy" @click="add(o.ref)"><span class="cp-lab">{{ o.head }}</span><span class="ui-one">{{ o.name }}</span></button>
          </div>
          <span v-if="error" class="fm-warn" role="alert">{{ error }}</span>
          <span v-if="!found.length" class="ui-pop__hint">{{ COMMON.noMatch }}</span>
          <span v-else-if="found.length > PAGE" class="ui-pop__hint">{{ COMMON.more(found.length - PAGE) }}</span>
        </Popover>
      </div>
    </div>`,
};
