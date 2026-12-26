import { computed, nextTick, reactive, ref } from "vue";
import { autoGrow } from "../autogrow.js";
import { COMMON } from "../labels/base.js";
import { Reason, Segmented, useTask } from "../ui/index.js";
import BlendCard from "./BlendCard.js";
import { batchItems, pushMissing } from "./cardQueue.js";
import { CARD, PUSH } from "./labels.js";
import Lines from "./Lines.js";
import { usePanel } from "./panelContext.js";
import TemplateCard from "./TemplateCard.js";

// 「等你动手」的几种卡的中间部分和按钮。外框（标签、标题、收起、报错）在 ChatDock.js。
// 每种卡都是同一套输入：card（后端给的）、draft（作者填到一半的，见 cardQueue.js 的 newDraft）、busy；
// 作者拿定主意就抛 answer，内容就是要发给后端的那份回答。

const cardProps = { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean };

// 输入框里的回车：输入法选字的不算
const onEnter = (e, run) => {
  if (e.isComposing || e.keyCode === 229) return;
  e.preventDefault();
  run();
};

// 卡最下面一行：左边 查看、跳过，右边 还缺什么、别的办法（card.more：[{ key, text }]）、次按钮、主按钮
const Foot = {
  props: { card: { type: Object, required: true }, busy: Boolean, skip: Boolean, blocked: Boolean, need: String, no: String, yes: String, busyText: String },
  emits: ["skip", "more", "no", "yes"],
  setup: () => ({ go: usePanel().go, COMMON, CARD }),
  template: `
    <div class="ch-acts">
      <button v-if="card.link" type="button" class="ui-lk ui-lk--s ch-acts__left" @click="go(card.link)">{{ COMMON.see }}</button>
      <button v-if="skip" type="button" class="ui-lk ui-lk--s ui-lk--gray ch-acts__left" :disabled="busy" @click="$emit('skip')">{{ CARD.skip }}</button>
      <span class="ui-sp"></span>
      <span v-if="need" class="ch-need">{{ need }}</span>
      <button v-for="m in card.more" :key="m.key" type="button" class="ui-b2" :disabled="busy" @click="$emit('more', m.key)">{{ m.text }}</button>
      <button v-if="no" type="button" class="ui-b2" :disabled="busy" @click="$emit('no')">{{ no }}</button>
      <button v-if="yes" type="button" class="ui-b1" :disabled="busy || blocked" @click="$emit('yes')">{{ busy ? busyText || COMMON.busy : yes }}</button>
    </div>`,
};

const changeLines = (card) =>
  [
    { label: CARD.changes, text: card.changes, tone: "changes" },
    { label: CARD.keeps, text: card.keeps, tone: "keeps" },
  ].filter((r) => r.text);

// 问题卡：要他看过再答的摆在前面（card.details），点子带名字（选项的 name），第一个是推荐的（card.why 是理由）。点一个选项就是回答；最后一行「自行填写」。没有选项的（开放问）直接给输入框。card.note：点选项时能附一句
const QuestionCard = {
  components: { Foot, Lines },
  props: cardProps,
  emits: ["answer"],
  setup(props, { emit }) {
    const input = ref(null);
    const ownOpen = ref(!props.card.options?.length || (!!props.draft.own && !props.card.note)); // 没有选项的、上次填过字的，直接给输入框
    async function toggleOwn() {
      ownOpen.value = !ownOpen.value;
      await nextTick();
      input.value?.focus();
    }
    const pick = (key) => emit("answer", { key, ...(props.card.note && { text: props.draft.own.trim() }) });
    const own = () => props.draft.own.trim() && !props.busy && emit("answer", { key: "own", text: props.draft.own.trim() });
    return { input, ownOpen, toggleOwn, pick, own, onEnter, COMMON, CARD };
  },
  template: `
    <div class="ch-leaf__body">
      <Lines v-if="card.details" :rows="card.details" />
      <input v-if="card.note" v-model="draft.own" type="text" class="ui-in" :placeholder="CARD.note" :aria-label="CARD.note" :disabled="busy">
      <button v-for="(o, i) in card.options" :key="o.key" type="button" class="ch-opt" :disabled="busy" @click="pick(o.key)">
        <b v-if="o.name" class="ch-opt__name">{{ o.name }}</b><span>{{ o.text }}</span><span v-if="o.effect" class="ch-opt__effect">{{ o.effect }}</span>
        <span v-if="card.why && !i" class="ch-opt__why">{{ CARD.why(card.why) }}</span></button>
      <button v-if="card.options?.length && card.free_text" type="button" class="ch-opt" :class="{ 'ch-opt--on': ownOpen }" :aria-expanded="ownOpen" :disabled="busy" @click="toggleOwn">{{ CARD.own }}</button>
      <div v-if="ownOpen" class="ch-fill">
        <input ref="input" v-model="draft.own" type="text" class="ui-in" :placeholder="CARD.ownHint" :aria-label="CARD.own" :disabled="busy" @keydown.enter="onEnter($event, own)">
        <button type="button" class="ui-b1" :disabled="busy || !draft.own.trim()" @click="own">{{ busy ? COMMON.busy : CARD.submit }}</button>
      </div>
    </div>
    <Foot v-if="card.link || card.skippable" :card="card" :busy="busy" :skip="card.skippable" @more="$emit('answer', { key: $event })" @skip="$emit('answer', { key: 'skip' })" />`,
};

// 确认卡：会动哪些、不会动哪些；升级时多一格卷名。按钮上的字由后端给具体动作
const ConfirmCard = {
  components: { Foot, Lines },
  props: cardProps,
  emits: ["answer"],
  setup(props, { emit }) {
    const yes = () => !props.busy && emit("answer", { key: "yes", ...(props.card.input && { text: props.draft.value.trim() }) });
    return { yes, onEnter, lines: computed(() => changeLines(props.card)), COMMON };
  },
  template: `
    <div class="ch-leaf__body">
      <Lines :rows="lines" />
      <label v-if="card.input" class="ch-kv ch-kv--mid"><span class="ch-kv__k">{{ card.input.label }}</span>
        <input v-model="draft.value" type="text" class="ui-in" :placeholder="card.input.placeholder" :disabled="busy" @keydown.enter="onEnter($event, yes)"></label>
    </div>
    <Foot :card="card" :busy="busy" :no="card.no || COMMON.cancel" :yes="card.yes" :busy-text="card.busy_text" @no="$emit('answer', { key: 'no' })" @yes="yes" />`,
};

// 开推的小卡：起点、推到哪、节奏（只第一次）、中途。缺一样就不能开始，旁边写缺什么。
// card.fill 是请 AI 想好空着的几格：一摆出来就先填上，他改过再开始；他已经打了字的不盖
const PushCard = {
  components: { Foot, Lines, Reason, Segmented },
  directives: { autoGrow },
  props: cardProps,
  emits: ["answer"],
  setup(props, { emit }) {
    const missing = computed(() => pushMissing(props.card, props.draft.push));
    const filling = reactive(useTask());
    async function fill() {
      const { push } = props.draft;
      const made = await props.card.fill();
      for (const key of ["origin", "ending", "pace"]) push[key] ||= made[key];
    }
    if (props.card.fill && missing.value) filling.run(fill);
    function yes() {
      const { until, steps, pace, mode, origin, ending } = props.draft.push;
      const answer = { key: "yes", origin: origin.trim(), ending: ending.trim(), until, mode };
      if (until === "steps") answer.steps = steps;
      if (props.card.push.needs_pace) answer.pace = pace;
      emit("answer", answer);
    }
    return { missing, filling, yes, lines: computed(() => changeLines(props.card)), COMMON, PUSH };
  },
  template: `
    <div class="ch-leaf__body">
      <label class="ch-kv ch-kv--mid"><span class="ch-kv__k">{{ PUSH.origin }}</span>
        <textarea v-model="draft.push.origin" v-auto-grow rows="1" class="ch-quiet" :class="{ 'ch-quiet--blank': !draft.push.origin.trim() }" :placeholder="PUSH.originHint" :disabled="busy"></textarea></label>
      <div class="ch-kv ch-kv--seg"><span class="ch-kv__k">{{ PUSH.until }}</span><div class="ch-seg">
        <Segmented v-model="draft.push.until" :options="PUSH.untils" :label="PUSH.until" small />
        <label v-if="draft.push.until === 'steps'" class="ch-steps"><input v-model.number="draft.push.steps" type="number" min="1" max="99" class="ui-in ui-in--s" :aria-label="PUSH.steps" :disabled="busy">{{ PUSH.stepUnit }}</label></div></div>
      <label class="ch-kv ch-kv--mid"><span class="ch-kv__k">{{ PUSH.ending }}</span>
        <textarea v-model="draft.push.ending" v-auto-grow rows="1" class="ch-quiet" :class="{ 'ch-quiet--blank': !draft.push.ending.trim() }" :placeholder="PUSH.endingHint" :disabled="busy"></textarea></label>
      <div v-if="card.push.needs_pace" class="ch-kv ch-kv--seg"><span class="ch-kv__k">{{ PUSH.pace }}</span><Segmented v-model="draft.push.pace" :options="PUSH.paces" :label="PUSH.pace" small /></div>
      <div class="ch-kv ch-kv--seg"><span class="ch-kv__k">{{ PUSH.mode }}</span><Segmented v-model="draft.push.mode" :options="PUSH.modes" :label="PUSH.mode" small /></div>
      <Lines :rows="lines" />
      <div v-if="filling.busy" class="ch-dots" role="status">{{ PUSH.filling }}<i></i><i></i><i></i></div>
      <div v-else-if="filling.error" class="ch-fail" role="alert"><Reason :text="filling.error" /></div>
    </div>
    <Foot :card="card" :busy="busy" :need="!filling.busy && missing ? COMMON.missing(PUSH[missing]) : ''" :no="COMMON.cancel" :yes="PUSH.submit" :busy-text="PUSH.busy" :blocked="!!missing"
          @no="$emit('answer', { key: 'no' })" @yes="yes" />`,
};

// 建议卡：新规则、新线、整张卡、改已有的东西。点「忽略」先出一格原因，可以空着
const ProposalCard = {
  components: { Foot, Lines },
  props: cardProps,
  emits: ["answer"],
  setup(props, { emit }) {
    const input = ref(null);
    const reasonOpen = ref(!!props.draft.reason);
    const rows = computed(() => (props.card.details || []).map((d) => ({ label: CARD.detail[d.key] || d.label, text: d.text })));
    const ignore = () => !props.busy && emit("answer", { key: "no", reason: props.draft.reason.trim() });
    async function askReason() {
      reasonOpen.value = true;
      await nextTick();
      input.value?.focus();
    }
    return { input, reasonOpen, rows, ignore, askReason, onEnter, COMMON, CARD };
  },
  template: `
    <div class="ch-leaf__body">
      <Lines :rows="rows" :diff="card.diff" />
      <div v-if="reasonOpen" class="ch-fill">
        <input ref="input" v-model="draft.reason" type="text" class="ui-in" :placeholder="CARD.reason" :aria-label="CARD.reason" :disabled="busy" @keydown.enter="onEnter($event, ignore)">
        <button type="button" class="ui-b2" :disabled="busy" @click="ignore">{{ COMMON.ignore }}</button>
      </div>
    </div>
    <Foot :card="card" :busy="busy" :no="reasonOpen ? '' : COMMON.ignore" :yes="card.yes || COMMON.adopt" @more="$emit('answer', { key: $event })" @no="askReason" @yes="$emit('answer', { key: 'yes' })" />`,
};

// 批量建议卡：每样一个勾、先全勾上，一次交上去。勾着的原样采纳，没勾的不要；能写意见的（card.talk），写了意见的那几样交给 AI 改
const BatchCard = {
  components: { Foot },
  props: cardProps,
  emits: ["answer"],
  setup(props, { emit }) {
    const ticked = computed(() => batchItems(props.card).filter((it) => !props.draft.off[it.id]));
    const noteOf = (it) => (props.card.talk && props.draft.notes[it.id]?.trim()) || "";
    const held = computed(() => ticked.value.filter(noteOf).map((it) => it.id));
    const picks = computed(() => ticked.value.filter((it) => !noteOf(it)).map((it) => it.id));
    const toggle = (it) => (props.draft.off[it.id] = !props.draft.off[it.id]);
    function yes() {
      const said = props.card.groups.flatMap((g) => g.items.filter((it) => held.value.includes(it.id)).map((it) => CARD.noteOn(g.of, it.name, noteOf(it))));
      emit("answer", { key: "yes", picks: picks.value, ...(said.length && { held: held.value, text: CARD.revise(said) }) });
    }
    return { held, picks, toggle, go: usePanel().go, yes, CARD, COMMON };
  },
  template: `
    <div class="ch-leaf__body">
      <div v-for="g in card.groups" :key="g.kind + g.of" class="ch-grp"><span class="ch-grp__name">{{ CARD.group[g.kind] }}{{ g.of && ' · ' + g.of }}</span>
        <div v-for="it in g.items" :key="it.id" class="ch-it" :class="{ 'ch-it--off': draft.off[it.id] }">
          <button type="button" class="ch-ck" role="checkbox" :aria-checked="!draft.off[it.id]" :aria-label="it.name" :disabled="busy" @click="toggle(it)"><i aria-hidden="true"></i></button>
          <div class="ch-it__main"><component :is="it.link ? 'button' : 'span'" :type="it.link ? 'button' : null" class="ch-it__name" @click="it.link && go(it.link)">{{ it.name }}</component>
          <span class="ch-it__text">{{ it.text }}</span></div>
          <input v-if="card.talk && !draft.off[it.id]" v-model="draft.notes[it.id]" type="text" class="ui-in ui-in--s ch-it__note" :placeholder="CARD.note1" :aria-label="CARD.noteFor(it.name)" :disabled="busy"></div></div>
    </div>
    <Foot :card="card" :busy="busy" :no="card.no || CARD.ignoreAll" :yes="CARD.pickedYes(card.yes || COMMON.adopt, picks.length, held.length)" :blocked="!picks.length && !held.length" @no="$emit('answer', { key: 'no' })" @yes="yes" />`,
};

// 活儿断了：写明原因和前面还在不在（在 card.body 里），从断的地方接着；card.no 是另一条路（「手动处理」）
const ErrorCard = {
  components: { Foot },
  props: cardProps,
  emits: ["answer"],
  setup: () => ({ COMMON }),
  template: `<Foot :card="card" :busy="busy" :no="card.no" :yes="card.yes || COMMON.resume" @more="$emit('answer', { key: $event })" @no="$emit('answer', { key: 'no' })" @yes="$emit('answer', { key: 'yes' })" />`,
};

// 加一种确认、提问都不用改这里：种类只管长相，写什么由后端给
export const CARDS = { question: QuestionCard, confirm: ConfirmCard, push: PushCard, proposal: ProposalCard, batch: BatchCard, template: TemplateCard, blend: BlendCard, error: ErrorCard };
