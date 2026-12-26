import { computed } from "vue";
import { COMMON, MARK, STEP, optionsOf } from "../labels/base.js";
import { LINE_CARD, PANEL, ROUTE } from "../labels/route.js";
import { Capsule, EditInPlace, FormActs, Glyph, LineChip, LinePicker, ResultMark, Segmented, isKept, useDraft } from "../ui/index.js";

const MANY_LINES = 8; // 线多于这么多：不全列出来，改成先搜再挑

// 右侧面板：一步的完整内容，从上到下和图上从左往右是同一个顺序：变故、选择、结果。
// readonly（卷纲页）：只看，给一个「前往修改」。
// 只改字的三处（变故、选择、结果）在这里原地改，点了别的步再回来，打的字还在；切换选项、添加选项、插入变故要重推后面，只把意图交出去。
export default {
  components: { Capsule, EditInPlace, FormActs, Glyph, LineChip, LinePicker, ResultMark, Segmented },
  props: {
    step: { type: Object, required: true },
    number: { type: [Number, String], required: true },
    zone: { type: Object, default: null }, // { id, no, name }
    lines: { type: Array, required: true },
    perform: { type: Function, default: null }, // 存改的字
    act: { type: Function, required: true }, // 别的动作：(type, 带什么) => Promise，失败的原因由 RouteMap 写
    busy: Boolean,
    firstInZone: Boolean,
    readonly: Boolean,
  },
  emits: ["close", "zone", "go", "switch", "add-option", "insert", "go-edit"],
  setup(props) {
    const keep = (field) => `step:${props.step.id}/${field}`;
    const edit = (field) => {
      const stepId = props.step.id;
      return (value) => props.perform({ type: "edit-step", stepId, field, value });
    };
    // 结果是一张小表单：达成没有、写了什么、另带的新情况
    const { draft, open, drop, save } = useDraft(() => keep("result"), () => ({ ok: true, text: "", extra: "", ...(props.step.result || {}), tone: props.step.result?.tone || "" }));
    // 新情况没写字就是没有新情况；写了字没选好坏，按「好」
    function saveResult() {
      const store = edit("result");
      save(({ ok, text, tone, extra }) => store({ ok, text: text.trim(), tone: extra.trim() ? tone || "good" : null, extra: extra.trim() }));
    }
    const options = computed(() => props.step.options || []);
    const OK = [
      { value: true, label: MARK.ok },
      { value: false, label: MARK.bad },
    ];
    const assign = (lineId) => props.act("assign-line", { stepIds: [props.step.id], lineId });
    return { draft, open, drop, saveResult, keep, edit, isKept, options, assign, OK, TONE: optionsOf(PANEL.tones), MANY_LINES, COMMON, PANEL, ROUTE, LINE_CARD, STEP, MARK };
  },
  template: `
    <aside class="rt-panel" :aria-label="PANEL.label" data-scroll="list">
      <div class="rt-panel__head">
        <span class="rt-panel__no">{{ ROUTE.step(number) }}</span>
        <button v-if="zone" type="button" class="rt-panel__zone" :title="zone.name" @click="$emit('zone', zone.id)"><span class="ui-one">{{ zone.no }} {{ zone.name }}</span> ›</button>
        <span class="ui-sp"></span>
        <button type="button" class="ui-icon ui-icon--s rt-panel__close" :aria-label="COMMON.close" @click="$emit('close')"><Glyph name="close" :size="12" /></button>
      </div>

      <div v-if="step.mark && !readonly" class="rt-notice">
        <span>{{ PANEL[step.mark] }}</span><span v-for="x in step.why" :key="x">{{ x }}</span>
        <div v-if="step.mark === 'natural'" class="rt-field__acts">
          <button type="button" class="ui-b2 ui-b2--s" :disabled="busy" @click="act('mark-step', { stepId: step.id, action: 'replace' })">{{ PANEL.replaceEvent }}</button>
          <button type="button" class="ui-lk ui-lk--s ui-lk--gray" :disabled="busy" @click="act('mark-step', { stepId: step.id, action: 'keep' })">{{ PANEL.keep }}</button>
        </div>
      </div>

      <div class="rt-field">
        <div class="rt-field__label"><span>{{ STEP.event }}</span><span class="ui-sp"></span>
          <button v-if="!readonly && step.event && !isKept(keep('event'))" type="button" class="rt-field__edit" @click="$refs.event.edit()">{{ PANEL.edit }}</button></div>
        <EditInPlace ref="event" :keep="keep('event')" :value="step.event || ''" :label="STEP.event" :save="edit('event')" multiline buttons required>
          <template #view><div class="rt-field__text" :class="step.event ? 'rt-field__text--event' : 'rt-field__text--empty'">{{ step.event || STEP.noEvent }}</div></template></EditInPlace>
      </div>

      <template v-if="step.pending">
        <div class="rt-field">
          <div class="rt-field__label"><span>{{ PANEL.aiOptions }}</span></div>
          <div class="rt-opts">
            <button v-for="(o, k) in options" :key="k" type="button" class="rt-opt rt-opt--ai" :disabled="busy" @click="act('pick-option', { stepId: step.id, index: k })">
              <i class="rt-opt__dot"></i><span class="rt-opt__text">{{ o }}</span><span class="rt-opt__act">{{ PANEL.pickThis }}</span></button>
          </div>
        </div>
        <div class="rt-note">{{ PANEL.pendingHint }}</div>
      </template>

      <template v-else>
        <div class="rt-field">
          <div class="rt-field__label"><span>{{ STEP.choice }}</span>
            <span v-if="options.length" class="rt-field__more">{{ readonly ? PANEL.otherOptions(options.length) : PANEL.otherOptionsSwitch(options.length) }}</span><span class="ui-sp"></span>
            <button v-if="!readonly && step.choice && !isKept(keep('choice'))" type="button" class="rt-field__edit" @click="$refs.choice.edit()">{{ PANEL.edit }}</button></div>
          <EditInPlace ref="choice" :keep="keep('choice')" :value="step.choice || ''" :label="STEP.choice" :save="edit('choice')" multiline buttons required><template #view>
            <div v-if="readonly" class="rt-field__text" :class="{ 'rt-field__text--empty': !step.choice }">{{ step.choice || STEP.unpushed }}</div>
            <div v-else class="rt-opts">
              <div v-if="step.choice" class="rt-opt rt-opt--on"><i class="rt-opt__dot"></i><span class="rt-opt__text">{{ step.choice }}</span><span class="rt-opt__act">{{ PANEL.current }}</span></div>
              <button v-for="(o, k) in options" :key="k" type="button" class="rt-opt" @click="$emit('switch', { stepId: step.id, index: k })">
                <i class="rt-opt__dot"></i><span class="rt-opt__text">{{ o }}</span><span class="rt-opt__act">{{ PANEL.switch }}</span></button>
              <button type="button" class="rt-opt rt-opt--new" @click="$emit('add-option', { stepId: step.id })"><i class="rt-opt__dot" aria-hidden="true">＋</i><span class="rt-opt__text">{{ PANEL.addOption }}</span></button>
            </div></template></EditInPlace>
        </div>

        <div class="rt-field">
          <div class="rt-field__label"><span>{{ STEP.result }}</span><span v-if="step.result && !draft" class="rt-field__more">{{ step.result.ok ? MARK.ok : MARK.bad }}</span><span class="ui-sp"></span>
            <button v-if="!readonly && !draft" type="button" class="rt-field__edit" @click="open()">{{ PANEL.edit }}</button></div>
          <div v-if="draft" class="rt-result-form">
            <Segmented v-model="draft.now.ok" :options="OK" :label="STEP.result" small />
            <textarea v-model="draft.now.text" class="ui-in" rows="2" :aria-label="STEP.result"></textarea>
            <div class="rt-result-form__label">{{ STEP.extra }}<span>{{ PANEL.extraHint }}</span></div>
            <Segmented v-model="draft.now.tone" :options="TONE" :label="STEP.extra" small />
            <textarea v-model="draft.now.extra" class="ui-in" rows="2" :aria-label="STEP.extra"></textarea>
            <FormActs small :busy="draft.busy" :error="draft.error" @submit="saveResult" @cancel="drop" />
          </div>
          <template v-else-if="step.result">
            <div class="rt-field__text"><ResultMark :kind="step.result.ok ? 'ok' : 'bad'" />{{ step.result.text }}</div>
            <div v-if="step.result.tone" class="rt-field__text"><ResultMark :kind="step.result.tone === 'good' ? 'up' : 'down'" />{{ step.result.extra }}<span class="rt-note"> {{ STEP.extra }}</span></div>
          </template>
          <div v-else class="rt-field__text rt-field__text--empty">{{ STEP.unpushed }}</div>
        </div>
      </template>

      <div class="rt-field" data-needs="lines">
        <div class="rt-field__label"><span>{{ PANEL.line }}</span><span v-if="!readonly" class="rt-field__more">{{ PANEL.lineHint }}</span></div>
        <div class="rt-field__acts">
          <template v-if="readonly"><LineChip :line="lines.find((l) => l.id === step.lineId) || null" look="pill" on /></template>
          <template v-else-if="lines.length > MANY_LINES">
            <LineChip :line="lines.find((l) => l.id === step.lineId) || null" look="pill" on />
            <LinePicker class="rt-field__picker" :lines="lines" :exclude="step.lineId ? [step.lineId] : []" :allow-none="!!step.lineId"
                        :busy="busy" @pick="assign" />
          </template>
          <template v-else>
            <LineChip v-for="l in lines" :key="l.id" :line="l" look="pill" :on="l.id === step.lineId" :aria-pressed="l.id === step.lineId"
                      @click="l.id !== step.lineId && assign(l.id)" />
            <LineChip look="pill" :on="!step.lineId" :aria-pressed="!step.lineId" @click="step.lineId && assign(null)" />
          </template>
        </div>
        <div v-if="step.lineBy && PANEL.lineBy[step.lineBy]" class="rt-note">{{ PANEL.lineBy[step.lineBy] }}</div>
      </div>

      <div v-if="!readonly" class="rt-field">
        <div class="rt-field__label"><span>{{ PANEL.stage }}</span><span v-if="zone" class="rt-field__more ui-one">{{ zone.no }} {{ zone.name }}</span></div>
        <div class="rt-field__acts" data-needs="stage">
          <button type="button" class="ui-b2 ui-b2--s" :disabled="busy || firstInZone" @click="act('split-stage', { stepId: step.id })">{{ PANEL.split }}</button>
          <span v-if="firstInZone" class="rt-note">{{ PANEL.splitFirst }}</span>
        </div>
        <div v-if="!step.pending" class="rt-field__acts">
          <button type="button" class="ui-b2 ui-b2--s" :title="PANEL.insertAfterTip" @click="$emit('insert', { afterStepId: step.id })">{{ LINE_CARD.insert }}</button>
          <span class="rt-note">{{ PANEL.insertAfter }}</span>
        </div>
        <div class="rt-field__acts"><button type="button" class="ui-lk ui-lk--s ui-lk--del" :disabled="busy" @click="act('delete-step', { stepId: step.id })">{{ PANEL.removeStep }}</button></div>
      </div>

      <div class="rt-foot">
        <span v-if="step.chapters">{{ PANEL.chapters(step.chapters) }}<template v-if="step.written"> ✓</template></span>
        <template v-if="step.refs && step.refs.length">
          <span>{{ PANEL.firstSeen }}</span>
          <Capsule v-for="r in step.refs" :key="r.ref" :head="r.head" :name="r.name" @click="$emit('go', r.ref)" />
        </template>
      </div>
      <template v-if="readonly">
        <div><button type="button" class="ui-b2 ui-b2--s" @click="$emit('go-edit', { stepId: step.id })">{{ PANEL.goEdit }}</button></div>
        <div class="rt-note">{{ PANEL.readonly }}</div>
      </template>
    </aside>`,
};
