import { computed, reactive, ref, watch } from "vue";
import { COMMON } from "../labels/base.js";
import { REVIEW } from "../review/labels.js";
import { needsCard } from "../review/model.js";
import OpinionBody from "../review/OpinionBody.js";
import { isTicked } from "../chatpanel/cardQueue.js";
import { useDraft, useTask } from "../ui/index.js";
import { INBOX } from "./labels.js";

// 一条：类别、标题（点了去它在的地方）、说明、「在对话中讨论」、右边的按钮。要当场选的列出几个选项；批量的每样一个勾。
// 点了按钮立刻变灰，不能点第二次；失败把原因写在这一条下面。审出来的意见多一个「修改」：写一句，AI 改这一条，改完还是这一条。
export default {
  components: { OpinionBody },
  props: { row: { type: Object, required: true }, perform: { type: Function, required: true }, failure: { type: String, default: "" }, doing: { type: String, default: "" } }, // doing 这张卡上正在干什么：要动这张卡的按钮等它做完
  emits: ["go", "discuss"],
  setup(props, { emit }) {
    const { busy, error, run, clear } = useTask();
    // 等的那件事做完了、这一条变了：上一回没做成的红字不留着
    watch(() => [props.doing, props.row.opinion?.busy, props.row.points?.map((p) => p.text).join()].join("|"), clear);
    const waits = (key) => !!props.doing && needsCard({ id: props.row.id, idea: props.row.opinion?.idea }, key);
    const tipOf = (b) => (waits(b.key) ? REVIEW.hold(props.doing) : b.tip || null);
    const off = reactive({}); // 他点过的，见 isTicked
    const isOn = (x) => isTicked(props.row, { off }, x);
    const things = computed(() => (props.row.groups || []).flatMap((g) => g.items.map((x) => ({ ...x, kind: INBOX.group[g.kind] || "", of: g.of }))));
    const picks = computed(() => things.value.filter(isOn).map((x) => x.id));
    const toggle = (x) => (off[x.id] = isOn(x));
    const give = (answer) => props.perform({ type: "inbox", id: props.row.id, answer });
    const answer = (key, more = {}) => run(() => give({ key, ...more }));
    const press = (b) => (b.key === "open" ? emit("discuss", props.row.id) : answer(b.key));

    // 打到一半的那句话跟着这一条走（换了阶段再回来还在），这一条没了就一起不要，见 app/desk.js
    const { draft: words, open, save, drop } = useDraft(() => `inbox:${props.row.id}/revise`, () => "");
    const saying = ref(!!words.value);
    function toggleSay() {
      saying.value = !saying.value;
      if (saying.value) open();
      else drop();
    }
    async function revise() {
      if (await save((text) => give({ key: "revise", text: text.trim() }))) saying.value = false;
    }
    watch(() => props.row.id, () => (saying.value = !!words.value));
    const styleOf = (b, i) => {
      if (b.primary) return props.row.kind === "tip" ? "cp-sb cp-sb--go" : "cp-pb";
      return i === 1 && props.row.buttons.length > 2 ? "cp-sb" : "cp-tb";
    };
    return { waits, tipOf, busy, error, isOn, things, picks, toggle, answer, press, words, saying, toggleSay, revise, styleOf, COMMON, INBOX, REVIEW };
  },
  template: `
    <article class="cp-it" :data-todo="row.id" :data-kind="row.kind">
      <span class="cp-it__kind" :class="'cp-it__kind--' + row.kind">{{ INBOX.kind[row.kind] }}</span>
      <div class="cp-it__main">
        <button v-if="row.link" type="button" class="cp-it__title ui-serif" @click="$emit('go', row.link)">{{ row.title }}</button>
        <b v-else class="cp-it__title ui-serif">{{ row.title }}</b>
        <p v-for="(p, i) in row.points" :key="i" class="cp-it__point"><b v-if="p.label" :class="p.tone && 'cp-it__fix'">{{ p.label }}</b>{{ p.text }}</p>
        <p class="cp-it__sub"><span v-if="row.groups">{{ INBOX.batchHint }}</span><span v-else-if="row.sub">{{ row.sub }}</span>
          <button type="button" class="cp-lk" @click="$emit('discuss', row.id)">{{ INBOX.discuss }}</button></p>
        <OpinionBody v-if="row.opinion" :item="row.opinion" :failure="failure" :open="saying" autofocus :model-value="words?.now || ''" :sending="!!words?.busy" @update:model-value="words.now = $event" @submit="revise" @go="$emit('go', $event)" />
        <div v-for="(d, i) in row.diff" :key="'d' + i" class="rv-diff"><b>{{ d.name }}</b><dl class="rv-ba"><dt>{{ REVIEW.before }}</dt><dd class="ui-serif">{{ d.before }}</dd><dt>{{ REVIEW.after }}</dt><dd class="ui-serif">{{ d.after || REVIEW.cut }}</dd></dl></div>
        <div v-if="row.ways.length" class="cp-it__ways"><button v-for="w in row.ways" :key="w.key" type="button" class="cp-way" :disabled="busy" @click="answer(w.key)"><i aria-hidden="true"></i><span><b class="ui-serif">{{ w.text }}</b><small v-if="w.effect">{{ w.effect }}</small></span></button></div>
        <template v-if="row.groups">
          <div v-for="x in things" :key="x.id" class="cp-lib" :class="{ 'cp-lib--off': !isOn(x) }">
            <button type="button" class="cp-ck" role="checkbox" :aria-checked="isOn(x)" :aria-label="x.name" :disabled="busy" @click="toggle(x)"><i aria-hidden="true">✓</i></button>
            <span class="cp-lib__text"><small>{{ [x.kind, x.of].filter(Boolean).join(' · ') }}</small><b class="ui-serif">{{ x.name }}</b><span class="ui-serif">{{ x.text }}</span></span></div>
          <div class="cp-it__take"><button type="button" class="cp-pb" :disabled="busy || !picks.length || waits('yes')" :title="tipOf({ key: 'yes' })" @click="answer('yes', { picks })">{{ INBOX.take(row.yes || COMMON.adopt, picks.length) }}</button><button type="button" class="cp-sb" :disabled="busy" @click="answer('no')">{{ INBOX.dropAll }}</button><button v-if="row.talk" type="button" class="cp-tb" :disabled="busy" @click="$emit('discuss', row.id)">{{ INBOX.oneByOne }}</button></div>
        </template>
        <p v-if="words?.error || (error && !row.buttons.length)" class="cp-it__error" role="alert">{{ words?.error || error }}</p>
      </div>
      <div v-if="!row.waiting && (busy || row.buttons.length)" class="cp-it__acts"><span v-if="busy" class="cp-sub">{{ COMMON.busy }}</span>
        <template v-else><button v-for="(b, i) in row.buttons" :key="b.key" type="button" :class="styleOf(b, i)" :disabled="waits(b.key)" :title="tipOf(b)" @click="press(b)">{{ b.text || INBOX.fill }}</button>
          <button v-if="row.opinion" type="button" class="cp-tb" :aria-expanded="saying" :disabled="!!words?.busy" @click="toggleSay">{{ saying ? COMMON.cancel : COMMON.edit }}</button>
          <p v-if="error" class="cp-it__error" role="alert">{{ error }}</p></template></div>
    </article>`,
};
