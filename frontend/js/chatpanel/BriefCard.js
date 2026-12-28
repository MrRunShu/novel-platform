import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { SayBar, SkillsUsed } from "../ui/index.js";
import EditLine from "./EditLine.js";
import { SmallCheck } from "./IdeaParts.js";
import { briefAnswer, briefChanges, briefEnds, briefLines, briefNames, briefReady, briefRedo, briefWeight, writeLine, writeWeight } from "./ideaEdits.js";
import { BRIEF, IDEA } from "./labels.js";

// 开写前先给他看：AI 把这一章补成完整的一段。他说的是黑字，AI 补的标黄；每一句能改、能去掉，AI 起的名字能换、能不要。
// 每句后面的 &#x2060; 让 × 不单独折到下一行。点「开始写」才写正文，写的就是这一段。装得太满时提议分成几章，不拆也照样能写。draft 见 ideaEdits.js。
export default {
  components: { EditLine, SayBar, SkillsUsed, SmallCheck },
  props: { card: { type: Object, required: true }, draft: { type: Object, required: true }, busy: Boolean },
  emits: ["answer"],
  setup(props, { emit }) {
    const idea = computed(() => props.card.draft);
    const locked = computed(() => props.busy || !!props.card.busy); // 正照意见重来时改的字交不上去，先不让改
    const lines = computed(() => briefLines(idea.value, props.draft));
    const weight = computed(() => briefWeight(idea.value, props.draft));
    const names = computed(() => briefNames(idea.value, props.draft));
    const byAi = computed(() => lines.value.filter((x) => x.ai).length + (weight.value.ai && weight.value.text ? 1 : 0));
    const changes = computed(() => briefChanges(idea.value));
    const write = (id, text) => writeLine(idea.value, props.draft, id, text);
    const writeStress = (text) => writeWeight(idea.value, props.draft, text);
    const drop = (id) => (props.draft.gone[id] = true);
    const gone = computed(() => Object.keys(props.draft.gone).length + (props.draft.weight === "" && idea.value.body.weight ? 1 : 0));
    // 删空了的一句，放回来时是原来的字
    function restore() {
      for (const id of Object.keys(props.draft.gone)) if (!props.draft.texts[id]?.trim()) delete props.draft.texts[id];
      props.draft.gone = {};
      if (props.draft.weight === "") props.draft.weight = null;
    }
    const rename = (name, text) => (props.draft.renamed[name] = text);
    const keepName = ({ name, called }) => called.trim() || delete props.draft.renamed[name]; // 清空了就还叫原来的，不要名字点「不要」
    const refuse = (name, no) => (props.draft.refused[name] = no);
    const ends = computed({ get: () => briefEnds(idea.value, props.draft), set: (now) => (props.draft.ends = now) });
    const ready = computed(() => briefReady(idea.value, props.draft));
    const yes = (onlyFirst) => emit("answer", briefAnswer(idea.value, props.draft, onlyFirst));
    function redo() {
      const reply = briefRedo(idea.value, props.draft);
      props.draft.asked = reply;
      emit("answer", reply);
    }
    return { idea, locked, lines, weight, names, byAi, changes, write, writeStress, drop, gone, restore, rename, keepName, refuse, ends, ready, yes, redo, BRIEF, COMMON, IDEA };
  },
  template: `
    <div class="ch-leaf__body">
      <div class="ch-brief ui-serif" :class="{ 'ch-brief--dim': locked }" role="group" :aria-label="BRIEF.whole" data-scroll="text"><template v-for="(x, i) in lines" :key="x.id"><span :class="{ 'ch-brief__ai': x.ai }" :data-line="x.id"><EditLine :model-value="x.text" :marks="x.ai ? [] : x.names" :label="BRIEF.line(i + 1)" :busy="locked" @update:model-value="write(x.id, $event)" @empty="drop(x.id)" />&#x2060;<button v-if="x.ai" type="button" class="ch-brief__x" :aria-label="BRIEF.drop" :title="BRIEF.drop" :disabled="locked" @click="drop(x.id)">×</button></span></template>
        <div v-if="weight.text" class="ch-brief__weight"><span :class="{ 'ch-brief__ai': weight.ai }" data-line="weight"><EditLine :model-value="weight.text" :label="BRIEF.weight" :busy="locked" @update:model-value="writeStress" @empty="writeStress('')" />&#x2060;<button v-if="weight.ai" type="button" class="ch-brief__x" :aria-label="BRIEF.drop" :title="BRIEF.drop" :disabled="locked" @click="writeStress('')">×</button></span></div></div>
      <div class="ch-say"><template v-if="byAi"><i class="ch-brief__key" aria-hidden="true"></i>{{ BRIEF.byAi(byAi) }}</template><template v-else>{{ BRIEF.allYours }}</template>
        <template v-if="gone">{{ BRIEF.gone(gone) }}<button type="button" class="ch-x ch-x--go ch-x--in" :disabled="locked" @click="restore">{{ BRIEF.restore }}</button></template></div>
      <div v-for="n in names" :key="n.name" class="ch-name" :class="{ 'ch-name--no': n.refused }" :data-name="n.name"><span class="ch-name__k">{{ BRIEF.newName }}</span>
        <template v-if="n.refused"><span class="ch-name__of">{{ BRIEF.unnamed(n.instead) }}</span><button type="button" class="ch-x ch-x--go" :disabled="locked" @click="refuse(n.name, false)">{{ BRIEF.rename(n.called) }}</button></template>
        <template v-else><input class="ch-name__in ui-serif" :value="n.called" maxlength="20" :style="{ width: Math.max(3, n.called.length) + 1.6 + 'em' }" :aria-label="BRIEF.nameOf(n.name)" :disabled="locked" @input="rename(n.name, $event.target.value)" @blur="keepName(n)" @keydown.enter="!$event.isComposing && $event.target.blur()">
          <span class="ch-name__of" :title="n.what">{{ n.said ? BRIEF.said(n.said) : n.what }}</span><button type="button" class="ch-x" :title="BRIEF.unnamed(n.instead)" :disabled="locked" @click="refuse(n.name, true)">{{ BRIEF.refuse }}</button></template></div>
      <div v-for="(g, i) in changes" :key="i" class="ch-changed"><b>{{ BRIEF.changed(g.wish, g.rows.length) }}</b><div v-for="(r, at) in g.rows" :key="at"><s v-if="r.before">{{ r.before }}</s> {{ r.now }}</div></div>
      <div v-if="idea.body.split" class="ch-split"><b>{{ BRIEF.full(idea.body.split.parts.length) }}</b><span>{{ idea.body.split.why }}</span>
        <ol><li v-for="(p, i) in idea.body.split.parts" :key="i">{{ p.about }}</li></ol>
        <div class="ch-split__act"><span class="ch-say">{{ BRIEF.restKept }}</span><button type="button" class="ui-b2" :disabled="locked || !ready" @click="yes(true)">{{ BRIEF.onlyFirst }}</button></div></div>
      <SayBar v-model="draft.opinion" :hint="BRIEF.opinion" :label="IDEA.opinion" :submit="IDEA.redo" :busy="locked" @submit="redo" />
      <SmallCheck v-model="ends" :busy="locked">{{ BRIEF.ends(idea.stage.name) }}</SmallCheck>
    </div>
    <div class="ch-acts"><SkillsUsed :names="idea.body.skills" /><span v-if="!idea.body.skills" class="ui-sp"></span>
      <button type="button" class="ui-b2" :title="IDEA.backTip" :disabled="locked" @click="$emit('answer', { key: 'no' })">{{ IDEA.back }}</button>
      <button type="button" class="ui-b1" :disabled="locked || !ready" @click="yes(false)">{{ busy ? COMMON.busy : BRIEF.start }}</button></div>`,
};
