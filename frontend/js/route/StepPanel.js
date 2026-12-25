import { computed } from "vue";
import { LINE_CARD, PANEL, ROUTE } from "../labels/route.js";
import Capsule from "../ui/Capsule.js";
import Glyph from "../ui/Glyph.js";
import LineChip from "../ui/LineChip.js";
import LinePicker from "../ui/LinePicker.js";
import ResultMark from "../ui/ResultMark.js";
import Segmented from "../ui/Segmented.js";

const MANY_LINES = 8; // 线多于这么多：不全列出来，改成先搜再挑

// 右侧面板：一步的完整内容，从上到下和图上从左往右是同一个顺序：变故、选择、结果。
// readonly（卷纲页）：只看，给一个「前往修改」。
// 只改字的三处（变故、选择、结果）在这里原地改，改完把新内容交出去；切换选项、添加选项、插入变故要重推后面，只把意图交出去。
// 改到一半的字记在 drafts 里（按步的 id）：点了别的步再回来，打的字还在。
export default {
  components: { Capsule, Glyph, LineChip, LinePicker, ResultMark, Segmented },
  props: {
    step: { type: Object, required: true },
    number: { type: [Number, String], required: true },
    zone: { type: Object, default: null }, // { id, no, name }
    lines: { type: Array, required: true },
    drafts: { type: Object, required: true }, // RouteMap 给的一个 reactive({})：{ [步的 id]: { field, text, result } }
    firstInZone: Boolean,
    readonly: Boolean,
  },
  emits: ["close", "zone", "edit", "switch", "add-option", "insert", "option", "assign", "split", "mark", "ref", "go-edit"],
  setup(props, { emit }) {
    const draft = computed(() => props.drafts[props.step.id] || null);
    const editing = computed(() => (draft.value ? draft.value.field : ""));
    function start(field) {
      const result = { ok: true, text: "", extra: "", ...(props.step.result || {}), tone: props.step.result?.tone || "" };
      props.drafts[props.step.id] = { field, text: props.step[field] || "", result };
    }
    const stop = () => delete props.drafts[props.step.id];
    // 变故、选择不能存成空的；结果可以只有达成没有字
    const canSave = computed(() => editing.value === "result" || !!draft.value?.text.trim());
    function save() {
      if (!canSave.value) return;
      const { field, text, result } = draft.value;
      stop();
      if (field !== "result") return emit("edit", { stepId: props.step.id, field, value: text.trim() });
      // 新情况没写字就是没有新情况；写了字没选好坏，按「好」
      const extra = result.extra.trim();
      emit("edit", { stepId: props.step.id, field, value: { ok: result.ok, text: result.text.trim(), tone: extra ? result.tone || "good" : null, extra } });
    }
    const options = computed(() => props.step.options || []);
    const OK = [
      { value: true, label: PANEL.ok },
      { value: false, label: PANEL.bad },
    ];
    const TONE = [
      { value: "good", label: PANEL.good },
      { value: "bad", label: PANEL.harm },
    ];
    return { draft, editing, start, stop, save, canSave, options, OK, TONE, MANY_LINES, PANEL, ROUTE, LINE_CARD };
  },
  template: `
    <aside class="rt-panel" :aria-label="PANEL.label" data-scroll="list">
      <div class="rt-panel__head">
        <span class="rt-panel__no">{{ ROUTE.step(number) }}</span>
        <button v-if="zone" type="button" class="rt-panel__zone" :title="zone.name" @click="$emit('zone', zone.id)"><span class="ui-one">{{ zone.no }} {{ zone.name }}</span> ›</button>
        <span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s rt-panel__close" :aria-label="PANEL.close" @click="$emit('close')"><Glyph name="close" :size="12" /></button>
      </div>

      <div v-if="step.mark && !readonly" class="rt-notice">
        <span>{{ PANEL[step.mark] }}</span>
        <div v-if="step.mark === 'natural'" class="rt-field__acts">
          <button type="button" class="ui-b2 ui-b2--s" @click="$emit('mark', { stepId: step.id, action: 'replace' })">{{ PANEL.replaceEvent }}</button>
          <button type="button" class="ui-lk ui-lk--s ui-lk--gray" @click="$emit('mark', { stepId: step.id, action: 'keep' })">{{ PANEL.keep }}</button>
        </div>
      </div>

      <div class="rt-field">
        <div class="rt-field__label"><span>{{ PANEL.event }}</span><span class="ui-sp"></span>
          <button v-if="!readonly && editing !== 'event' && step.event" type="button" class="rt-field__edit" @click="start('event')">{{ PANEL.edit }}</button></div>
        <template v-if="editing === 'event'">
          <textarea v-model="draft.text" class="ui-in" rows="3" :aria-label="PANEL.event"></textarea>
          <div class="rt-field__acts"><button type="button" class="ui-b1 ui-b1--s" :disabled="!canSave" @click="save">{{ PANEL.save }}</button><button type="button" class="ui-b2 ui-b2--s" @click="stop">{{ PANEL.cancel }}</button>
            <span v-if="!canSave" class="rt-note">{{ PANEL.needText(PANEL.event) }}</span></div>
        </template>
        <div v-else-if="step.event" class="rt-field__text rt-field__text--event">{{ step.event }}</div>
        <div v-else class="rt-field__text rt-field__text--empty">{{ ROUTE.noEvent }}</div>
      </div>

      <template v-if="step.pending">
        <div class="rt-field">
          <div class="rt-field__label"><span>{{ PANEL.aiOptions }}</span></div>
          <div class="rt-opts">
            <button v-for="(o, k) in options" :key="k" type="button" class="rt-opt rt-opt--ai" @click="$emit('option', { stepId: step.id, index: k })">
              <i class="rt-opt__dot"></i><span class="rt-opt__text">{{ o }}</span><span class="rt-opt__act">{{ PANEL.pickThis }}</span></button>
          </div>
        </div>
        <div class="rt-note">{{ PANEL.pendingHint }}</div>
      </template>

      <template v-else>
        <div class="rt-field">
          <div class="rt-field__label"><span>{{ PANEL.choice }}</span>
            <span v-if="options.length && editing !== 'choice'" class="rt-field__more">{{ readonly ? PANEL.otherOptions(options.length) : PANEL.otherOptionsSwitch(options.length) }}</span><span class="ui-sp"></span>
            <button v-if="!readonly && editing !== 'choice' && step.choice" type="button" class="rt-field__edit" @click="start('choice')">{{ PANEL.edit }}</button></div>
          <template v-if="editing === 'choice'">
            <textarea v-model="draft.text" class="ui-in" rows="3" :aria-label="PANEL.choice"></textarea>
            <div class="rt-field__acts"><button type="button" class="ui-b1 ui-b1--s" :disabled="!canSave" @click="save">{{ PANEL.save }}</button><button type="button" class="ui-b2 ui-b2--s" @click="stop">{{ PANEL.cancel }}</button>
              <span v-if="!canSave" class="rt-note">{{ PANEL.needText(PANEL.choice) }}</span></div>
          </template>
          <div v-else-if="readonly" class="rt-field__text" :class="{ 'rt-field__text--empty': !step.choice }">{{ step.choice || PANEL.notPushed }}</div>
          <div v-else class="rt-opts">
            <div v-if="step.choice" class="rt-opt rt-opt--on"><i class="rt-opt__dot"></i><span class="rt-opt__text">{{ step.choice }}</span><span class="rt-opt__act">{{ PANEL.current }}</span></div>
            <button v-for="(o, k) in options" :key="k" type="button" class="rt-opt" @click="$emit('switch', { stepId: step.id, index: k })">
              <i class="rt-opt__dot"></i><span class="rt-opt__text">{{ o }}</span><span class="rt-opt__act">{{ PANEL.switch }}</span></button>
            <button type="button" class="rt-opt rt-opt--new" @click="$emit('add-option', { stepId: step.id })"><i class="rt-opt__dot" aria-hidden="true">＋</i><span class="rt-opt__text">{{ PANEL.addOption }}</span></button>
          </div>
        </div>

        <div class="rt-field">
          <div class="rt-field__label"><span>{{ PANEL.result }}</span><span v-if="step.result && editing !== 'result'" class="rt-field__more">{{ step.result.ok ? PANEL.ok : PANEL.bad }}</span><span class="ui-sp"></span>
            <button v-if="!readonly && editing !== 'result'" type="button" class="rt-field__edit" @click="start('result')">{{ PANEL.edit }}</button></div>
          <div v-if="editing === 'result'" class="rt-result-form">
            <Segmented v-model="draft.result.ok" :options="OK" :label="PANEL.result" small />
            <textarea v-model="draft.result.text" class="ui-in" rows="2" :aria-label="PANEL.result"></textarea>
            <div class="rt-result-form__label">{{ PANEL.extra }}<span>{{ PANEL.extraHint }}</span></div>
            <Segmented v-model="draft.result.tone" :options="TONE" :label="PANEL.extra" small />
            <textarea v-model="draft.result.extra" class="ui-in" rows="2" :aria-label="PANEL.extra"></textarea>
            <div class="rt-field__acts"><button type="button" class="ui-b1 ui-b1--s" @click="save">{{ PANEL.save }}</button><button type="button" class="ui-b2 ui-b2--s" @click="stop">{{ PANEL.cancel }}</button></div>
          </div>
          <template v-else-if="step.result">
            <div class="rt-field__text"><ResultMark :kind="step.result.ok ? 'ok' : 'bad'" />{{ step.result.text }}</div>
            <div v-if="step.result.tone" class="rt-field__text"><ResultMark :kind="step.result.tone === 'good' ? 'up' : 'down'" />{{ step.result.extra }}<span class="rt-note"> {{ PANEL.extra }}</span></div>
          </template>
          <div v-else class="rt-field__text rt-field__text--empty">{{ PANEL.notPushed }}</div>
        </div>
      </template>

      <div class="rt-field">
        <div class="rt-field__label"><span>{{ PANEL.line }}</span><span v-if="!readonly" class="rt-field__more">{{ PANEL.lineHint }}</span></div>
        <div class="rt-field__acts">
          <template v-if="readonly"><LineChip :line="lines.find((l) => l.id === step.lineId) || null" look="pill" on /></template>
          <template v-else-if="lines.length > MANY_LINES">
            <LineChip :line="lines.find((l) => l.id === step.lineId) || null" look="pill" on />
            <LinePicker class="rt-field__picker" :lines="lines" :exclude="step.lineId ? [step.lineId] : []" :allow-none="!!step.lineId"
                        @pick="$emit('assign', { stepIds: [step.id], lineId: $event })" />
          </template>
          <template v-else>
            <LineChip v-for="l in lines" :key="l.id" :line="l" look="pill" :on="l.id === step.lineId" :aria-pressed="l.id === step.lineId"
                      @click="l.id !== step.lineId && $emit('assign', { stepIds: [step.id], lineId: l.id })" />
            <LineChip look="pill" :on="!step.lineId" :aria-pressed="!step.lineId" @click="step.lineId && $emit('assign', { stepIds: [step.id], lineId: null })" />
          </template>
        </div>
        <div v-if="step.lineBy && PANEL.lineBy[step.lineBy]" class="rt-note">{{ PANEL.lineBy[step.lineBy] }}</div>
      </div>

      <div v-if="!readonly" class="rt-field">
        <div class="rt-field__label"><span>{{ PANEL.stage }}</span><span v-if="zone" class="rt-field__more ui-one">{{ zone.no }} {{ zone.name }}</span></div>
        <div class="rt-field__acts">
          <button type="button" class="ui-b2 ui-b2--s" :disabled="firstInZone" @click="$emit('split', { stepId: step.id })">{{ PANEL.split }}</button>
          <span v-if="firstInZone" class="rt-note">{{ PANEL.splitFirst }}</span>
        </div>
        <div v-if="!step.pending" class="rt-field__acts">
          <button type="button" class="ui-b2 ui-b2--s" :title="PANEL.insertAfterTip" @click="$emit('insert', { afterStepId: step.id })">{{ LINE_CARD.insert }}</button>
          <span class="rt-note">{{ PANEL.insertAfter }}</span>
        </div>
      </div>

      <div class="rt-foot">
        <span v-if="step.chapters">{{ PANEL.chapters(step.chapters) }}<template v-if="step.written"> ✓</template></span>
        <template v-if="step.refs && step.refs.length">
          <span>{{ PANEL.firstSeen }}</span>
          <Capsule v-for="r in step.refs" :key="r.id" :head="r.head" :name="r.name" @click="$emit('ref', r)" />
        </template>
      </div>
      <template v-if="readonly">
        <div><button type="button" class="ui-b2 ui-b2--s" @click="$emit('go-edit', { stepId: step.id })">{{ PANEL.goEdit }}</button></div>
        <div class="rt-note">{{ PANEL.readonly }}</div>
      </template>
    </aside>`,
};
