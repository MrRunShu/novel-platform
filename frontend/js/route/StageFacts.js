import { OUTCOMES, SLOW, STAGE_PACES } from "../labels/base.js";
import { STAGE_PANEL } from "../labels/stageRoute.js";
import { EditInPlace, Segmented, useTask } from "../ui/index.js";

const CELLS = ["situation", "goal", "ending"];

// 图右边那一小块里的一张阶段卡。actions 给了就能改：字点了变输入框，离开就存；还没写到的转折点能换、能删；
// 正写着的这一张，最下面是「这个阶段到这里结束」。写完的标着目标最后怎么样了，四种里的一种，能改。
export default {
  components: { EditInPlace, Segmented },
  props: {
    stage: { type: Object, required: true }, // stageStory.js 的一张阶段卡
    last: Boolean, // 眼下这一张
    started: Boolean, // 这一张里写过章没有
    busy: Boolean, // AI 正在这张卡上干活
    actions: { type: Object, default: null }, // 见 StageRoute 的 stageActions
  },
  setup(props) {
    const { busy: saving, error, run } = useTask();
    const save = (cells) => run(() => props.actions.save(props.stage.id, cells));
    const stored = (turns) => turns.map((t) => ({ text: t.text, chapter_id: t.chapterId || null }));
    // 舒缓的阶段不设转折点：还没写到的一起拿掉
    const setPace = (pace) => save(pace === SLOW ? { pace, turns: stored(props.stage.turns.filter((t) => t.written)) } : { pace });
    const dropTurn = (i) => save({ turns: stored(props.stage.turns.filter((_, at) => at !== i)) });
    const swapTurn = (i) => run(() => props.actions.swapTurn(props.stage.id, i));
    const askTurn = () => run(() => props.actions.askTurn(props.stage.id));
    const end = () => run(() => props.actions.end(props.stage.id));
    return { saving, error, save, setPace, dropTurn, swapTurn, askTurn, end, CELLS, OUTCOMES, P: STAGE_PANEL, STAGE_PACES };
  },
  template: `
    <div class="sr-panel__body" data-scroll="text">
      <div v-if="actions" class="sr-stage__hint">{{ P.editHint }}</div>
      <div v-if="error" class="sr-stage__error" role="alert">{{ error }}</div>
      <dl class="sr-facts sr-facts--stage">
        <template v-for="key in CELLS" :key="key"><dt>{{ P[key] }}</dt><dd>
          <EditInPlace v-if="actions" class="sr-edit ui-serif" :class="{ 'sr-edit--none': !stage[key] }" :keep="'stage:' + stage.id + '/' + key" :value="stage[key]" :label="P[key]" :placeholder="P.optional" :save="(text) => actions.save(stage.id, { [key]: text })" multiline />
          <span v-else class="ui-serif">{{ stage[key] || P.empty }}</span></dd></template>
        <template v-if="stage.ended && actions || stage.outcome"><dt>{{ P.outcome }}</dt><dd>
          <div v-if="actions" class="sr-ways" role="radiogroup" :aria-label="P.outcome"><button v-for="x in OUTCOMES" :key="x" type="button" role="radio" :aria-checked="stage.outcome === x" :disabled="saving" @click="stage.outcome !== x && save({ outcome: x })">{{ x }}</button></div>
          <template v-else>{{ stage.outcome }}</template></dd></template>
        <dt>{{ P.pace }}</dt><dd><Segmented v-if="actions" class="sr-paces" :model-value="stage.pace" :options="STAGE_PACES.map((x) => ({ ...x, disabled: !!saving }))" :label="P.pace" @update:model-value="setPace" /><template v-else>{{ stage.pace || P.empty }}</template></dd>
        <dt>{{ P.turn }}</dt><dd>
          <div v-for="(t, i) in stage.turns" :key="t.text" class="sr-turnrow"><i class="sr-mk sr-mk--turn"></i><span class="ui-serif">{{ t.text }}</span>
            <template v-if="actions && !t.written && !stage.ended"><button type="button" class="sr-swap" :disabled="saving || busy" :data-tip="P.swapTurn" :aria-label="P.swapTurn" @click="swapTurn(i)"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="M15.6 10.4a5.7 5.7 0 1 1-1.7-4.4M14.4 2.8v3.5h-3.5"/></svg></button>
              <button type="button" class="sr-link sr-link--quiet" :disabled="saving" @click="dropTurn(i)">{{ P.dropTurn }}</button></template></div>
          <span v-if="!stage.turns.length" class="sr-muted">{{ P.noTurns }}</span><div v-else-if="stage.turns.some((t) => !t.written)" class="sr-facts__sub">{{ P.turnPending }}</div>
          <button v-if="actions && stage.canTurn && last && !stage.turns.some((t) => !t.written)" type="button" class="sr-link sr-link--quiet" :disabled="saving || busy" @click="askTurn">{{ P.askTurn }}</button></dd>
        <dt>{{ P.refs }}</dt><dd><span v-for="r in stage.refs" :key="r" class="sr-chip">{{ r }}</span><span v-if="!stage.refs.length" class="sr-muted">{{ P.noRefs }}</span></dd>
        <template v-if="stage.after"><dt>{{ P.changed }}</dt><dd><div class="sr-change ui-serif"><div><s>{{ P.before }}</s>{{ stage.before }}</div><span>→</span><div><s>{{ P.after }}</s>{{ stage.after }}</div></div></dd></template>
      </dl>
      <div v-if="actions && last && !stage.ended && started" class="sr-panel__acts"><button type="button" class="sr-button" :disabled="saving || busy" :data-tip="P.endTip" @click="end">{{ P.end }}</button></div>
    </div>`,
};
