import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { useTask } from "../ui/index.js";
import { INBOX } from "./labels.js";
import { inboxRows, todoCount } from "./model.js";

const TAG = { decision: "ui-kd--ok", issue: "", new: "ui-kd--ai", error: "ui-kd--err", tip: "" };

// 一行：类别、内容（点了去它在的地方）、一句说明、「在对话中讨论」、右边的按钮。
// 点了按钮立刻变灰，不能点第二次；失败把原因写在这一行下面。
const Row = {
  props: { row: { type: Object, required: true }, perform: { type: Function, required: true } },
  emits: ["go", "discuss"],
  setup(props) {
    const { busy, error, run } = useTask();
    const { row } = props;
    const answer = (key) => run(() => props.perform({ type: "inbox", id: row.id, answer: { key, ...(row.pick && { picks: [row.pick] }) } }));
    return { busy, error, answer, TAG, COMMON, INBOX };
  },
  template: `
    <div class="cp-todo" :data-todo="row.rowId">
      <span class="ui-kd cp-todo__kind" :class="TAG[row.kind]">{{ INBOX.kind[row.kind] }}</span>
      <span class="cp-todo__main">
        <button v-if="row.link" type="button" class="cp-todo__title cp-todo__title--link" @click="$emit('go', row.link)">{{ row.title }}</button>
        <span v-else class="cp-todo__title">{{ row.title }}</span>
        <span class="cp-todo__sub"><span v-if="row.sub">{{ row.sub }}</span>
          <button v-if="row.discuss" type="button" data-needs="chat" class="cp-todo__talk" :class="{ 'cp-todo__talk--first': !row.sub }" @click="$emit('discuss', row.id)">{{ INBOX.discuss }}</button></span>
        <span v-if="error" class="cp-todo__error" role="alert">{{ error }}</span>
      </span>
      <span class="cp-todo__acts">
        <span v-if="busy" class="ui-pm">{{ COMMON.busy }}</span>
        <template v-else>
          <button v-for="b in row.buttons" :key="b.key" type="button" class="ui-lk ui-lk--s" :class="{ 'ui-lk--gray': !b.primary }"
                  @click="b.key === 'open' ? $emit('discuss', row.id) : answer(b.key)">{{ b.text }}</button>
        </template>
      </span>
    </div>`,
};

// 待处理：要作者决定的、查出的问题、待入库的、报错四类，另有优化建议（排最后，不算进件数）。
// 和聊天里等处理的卡是同一份数据、同一种回答（model.js 的 inboxRows）。批量的一条在这里展开成一样一行。
export default {
  components: { Row },
  props: {
    items: { type: Array, required: true },
    filter: { type: String, default: "all" },
    blank: Boolean, // 空白卡：还什么都没有
    perform: { type: Function, required: true },
  },
  emits: ["update:filter", "go", "discuss"],
  setup(props) {
    const { busy, error, run } = useTask();
    const rows = computed(() => inboxRows(props.items));
    const count = computed(() => todoCount(props.items));
    const tabs = computed(() => Object.keys(INBOX.kind).filter((k) => k !== "tip" || rows.value.some((r) => r.kind === "tip")));
    const shown = computed(() => (props.filter === "all" ? rows.value : rows.value.filter((r) => r.kind === props.filter)));
    const emptyText = computed(() => (props.blank ? INBOX.blank : props.filter === "all" ? INBOX.done : INBOX.noneOfKind));
    const reviewAgain = () => run(() => props.perform({ type: "review-again" }));
    return { busy, error, count, tabs, shown, emptyText, reviewAgain, COMMON, INBOX };
  },
  template: `
    <section class="ui-card cp-pan cp-inbox" :aria-label="INBOX.title">
      <div class="cp-pan__head cp-inbox__head">
        <span class="ui-kick">{{ INBOX.title }}</span><span v-if="count" class="ui-pm">{{ INBOX.count(count) }}</span>
        <button v-if="filter === 'issue'" type="button" class="ui-lk ui-lk--s" data-needs="chat" :disabled="busy" @click="reviewAgain">{{ busy ? COMMON.busy : INBOX.again }}</button>
        <span class="ui-sp"></span>
        <span class="cp-filters" role="radiogroup" :aria-label="INBOX.filterLabel">
          <button v-for="t in ['all', ...tabs]" :key="t" type="button" class="cp-filter" :class="{ 'cp-filter--on': t === filter }" role="radio" :aria-checked="t === filter"
                  @click="$emit('update:filter', t)">{{ INBOX.kind[t] || COMMON.all }}</button>
        </span>
      </div>
      <span v-if="error" class="fm-warn cp-pan__error" role="alert">{{ error }}</span>
      <div class="cp-pan__body" data-scroll="list">
        <div v-if="!shown.length" class="cp-inbox__empty">{{ emptyText }}</div>
        <Row v-for="r in shown" :key="r.rowId" :row="r" :perform="perform" @go="$emit('go', $event)" @discuss="$emit('discuss', $event)" />
      </div>
    </section>`,
};
