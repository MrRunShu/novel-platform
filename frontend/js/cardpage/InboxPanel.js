import { computed, reactive } from "vue";
import { COMMON } from "../labels/base.js";
import { useTask } from "../ui/index.js";
import { INBOX } from "./labels.js";
import { inboxRows } from "./model.js";

// 一条：类别、标题（点了去它在的地方）、说明、「在对话中讨论」、右边的按钮。要当场选的列出几个选项；批量的每样一个勾。
// 点了按钮立刻变灰，不能点第二次；失败把原因写在这一条下面。
const Row = {
  props: { row: { type: Object, required: true }, perform: { type: Function, required: true } },
  emits: ["go", "discuss"],
  setup(props, { emit }) {
    const { busy, error, run } = useTask();
    const off = reactive(new Set()); // 去掉勾的
    const things = computed(() => (props.row.groups || []).flatMap((g) => g.items.map((x) => ({ ...x, kind: INBOX.group[g.kind] || "", of: g.of }))));
    const picks = computed(() => things.value.filter((x) => !off.has(x.id)).map((x) => x.id));
    const toggle = (id) => (off.has(id) ? off.delete(id) : off.add(id));
    const answer = (key, more = {}) => run(() => props.perform({ type: "inbox", id: props.row.id, answer: { key, ...more } }));
    const press = (b) => (b.key === "open" ? emit("discuss", props.row.id) : answer(b.key));
    return { busy, error, off, things, picks, toggle, answer, press, COMMON, INBOX };
  },
  template: `
    <article class="cp-it" :data-todo="row.id" :data-kind="row.kind">
      <span class="cp-it__kind" :class="'cp-it__kind--' + row.kind">{{ INBOX.kind[row.kind] }}</span>
      <div class="cp-it__main">
        <button v-if="row.link" type="button" class="cp-it__title ui-serif" @click="$emit('go', row.link)">{{ row.title }}</button>
        <b v-else class="cp-it__title ui-serif">{{ row.title }}</b>
        <p v-for="(p, i) in row.points" :key="i" class="cp-it__point"><b v-if="p.label" :class="p.tone && 'cp-it__fix'">{{ p.label }}</b>{{ p.text }}</p>
        <p class="cp-it__sub"><template v-if="row.groups">{{ INBOX.batchHint }}</template><template v-else-if="row.sub">{{ row.sub }}</template>
          <button type="button" class="cp-lk" @click="$emit('discuss', row.id)">{{ INBOX.discuss }}</button></p>
        <div v-if="row.ways.length" class="cp-it__ways"><button v-for="w in row.ways" :key="w.key" type="button" class="cp-way" :disabled="busy" @click="answer(w.key)"><i aria-hidden="true"></i><span><b class="ui-serif">{{ w.text }}</b><small v-if="w.effect">{{ w.effect }}</small></span></button></div>
        <template v-if="row.groups">
          <div v-for="x in things" :key="x.id" class="cp-lib" :class="{ 'cp-lib--off': off.has(x.id) }">
            <button type="button" class="cp-ck" role="checkbox" :aria-checked="!off.has(x.id)" :aria-label="x.name" :disabled="busy" @click="toggle(x.id)"><i aria-hidden="true">✓</i></button>
            <span class="cp-lib__text"><small>{{ [x.kind, x.of].filter(Boolean).join(' · ') }}</small><b class="ui-serif">{{ x.name }}</b><span class="ui-serif">{{ x.text }}</span></span></div>
          <div class="cp-it__take"><button type="button" class="cp-pb" :disabled="busy || !picks.length" @click="answer('yes', { picks })">{{ INBOX.take(row.yes || COMMON.adopt, picks.length) }}</button><button type="button" class="cp-sb" :disabled="busy" @click="answer('no')">{{ INBOX.dropAll }}</button></div>
        </template>
        <p v-if="error" class="cp-it__error" role="alert">{{ error }}</p>
      </div>
      <div v-if="busy || row.buttons.length" class="cp-it__acts"><span v-if="busy" class="cp-sub">{{ COMMON.busy }}</span>
        <template v-else><button v-for="(b, i) in row.buttons" :key="b.key" type="button" :class="b.primary ? 'cp-pb' : i === 1 && row.buttons.length > 2 ? 'cp-sb' : 'cp-tb'" :title="b.tip || null" @click="press(b)">{{ b.text || INBOX.fill }}</button></template></div>
    </article>`,
};

// 「审核」页签：现在放的是等他定的那些事（要选的、查出的问题、等点头的、报错），另有建议（排最后，不算进件数）。
// 和聊天里等处理的卡是同一份数据、同一种回答，这边定了那边跟着收。
export default {
  components: { Row },
  props: {
    items: { type: Array, required: true },
    count: { type: Number, required: true }, // 等他定几件，页头、页签上是同一个数
    filter: { type: String, default: "all" },
    perform: { type: Function, required: true },
  },
  emits: ["update:filter", "go", "discuss"],
  setup(props) {
    const rows = computed(() => inboxRows(props.items));
    const tabs = computed(() => [{ key: "all", text: COMMON.all, n: props.count }, ...Object.entries(INBOX.kind).map(([key, text]) => ({ key, text, n: rows.value.filter((r) => r.kind === key).length }))].filter((t) => t.key === "all" || t.n));
    const now = computed(() => (tabs.value.some((t) => t.key === props.filter) ? props.filter : "all")); // 这一类处理完了，自己回到全部
    const shown = computed(() => (now.value === "all" ? rows.value : rows.value.filter((r) => r.kind === now.value)));
    const hasTips = computed(() => rows.value.some((r) => r.kind === "tip"));
    return { rows, tabs, now, shown, hasTips, INBOX };
  },
  template: `
    <div v-if="!rows.length" class="cp-empty" data-land="inbox"><i class="cp-empty__mark" aria-hidden="true">✓</i><b>{{ INBOX.done }}</b><span>{{ INBOX.about }}</span></div>
    <div v-else class="cp-inbox" data-land="inbox" data-scroll="list">
      <div class="cp-inbox__head"><span class="cp-inbox__tabs" role="radiogroup" :aria-label="INBOX.filterLabel"><button v-for="t in tabs" :key="t.key" type="button" class="cp-chip" role="radio" :aria-checked="t.key === now" @click="$emit('update:filter', t.key)">{{ t.text }} {{ t.n }}</button></span>
        <span class="ui-sp"></span><span v-if="hasTips" class="cp-sub">{{ INBOX.tipsNote }}</span></div>
      <Row v-for="r in shown" :key="r.id" :row="r" :perform="perform" @go="$emit('go', $event)" @discuss="$emit('discuss', $event)" />
    </div>`,
};
