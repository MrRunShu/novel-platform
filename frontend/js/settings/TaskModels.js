import { computed } from "vue";
import { TASKS } from "../labels/settings.js";
import { Glyph, SelectMenu } from "../ui/index.js";
import { allModels, modelKey, parseKey } from "./modelOptions.js";

const COMPACT_STEPS = [20, 40, 60, 70, 80, 90];
const RECOMMENDED = "auto"; // 下拉里「推荐」那一项的值；存的时候是 null

// 「模型分配」一页：默认模型、六项任务各用哪个模型和思考强度、自动压缩对话。
// 可选的模型不足两个时六行锁住：分开指定没有意义。
export default {
  components: { Glyph, SelectMenu },
  props: { settings: { type: Object, required: true } },
  emits: ["default", "assign", "compact", "go-providers"],
  setup(props, { emit }) {
    const models = computed(() => allModels(props.settings).map((m) => ({ ...m, label: TASKS.modelLabel(m.providerLabel, m.model) })));
    const locked = computed(() => models.value.length < 2);
    const defaultValue = computed(() => {
      const d = props.settings.default;
      const now = d.chosen.model ? d.chosen : d.using || {};
      return modelKey(now.provider, now.model);
    });
    const rows = computed(() =>
      TASKS.rows.map((row) => {
        const task = props.settings.tasks[row.id];
        const efforts = task.using?.efforts || [];
        return {
          ...row,
          value: modelKey(task.chosen.provider, task.chosen.model),
          own: !!task.chosen.model,
          effort: task.using?.effort || "",
          efforts: efforts.length ? [{ value: "", label: TASKS.efforts[""] }, ...efforts.map((e) => ({ value: e, label: TASKS.efforts[e] }))] : [],
          chosen: task.chosen,
        };
      }),
    );
    const taskOptions = computed(() => [{ value: "", label: TASKS.useDefault }, ...models.value]);
    const compactOptions = computed(() => [
      { value: RECOMMENDED, label: TASKS.recommended(props.settings.tasks.chat.using?.recommended_percent) },
      ...COMPACT_STEPS.map((n) => ({ value: n, label: n + "%" })),
      { value: "off", label: TASKS.off },
    ]);
    const setDefault = (key) => emit("default", parseKey(key));
    // 换模型时强度清掉（新模型不一定有那一档）；只改强度时带上已经选的家和模型，不能把「用默认」变成写死
    const setModel = (row, key) => emit("assign", { task: row.id, ...parseKey(key), effort: "" });
    const setEffort = (row, effort) => emit("assign", { task: row.id, provider: row.chosen.provider, model: row.chosen.model, effort });
    const setCompact = (value) => emit("compact", value === RECOMMENDED ? null : value);
    return { models, locked, defaultValue, rows, taskOptions, compactOptions, setDefault, setModel, setEffort, setCompact, TASKS, RECOMMENDED };
  },
  template: `
    <div class="st-body st-body--one">
      <div class="st-block"><div class="st-block__text"><b>{{ TASKS.default }}</b><span>{{ TASKS.defaultNote }}</span></div><span class="ui-sp"></span>
        <SelectMenu :options="models" :model-value="defaultValue" :label="TASKS.default" :placeholder="TASKS.none" :disabled="!models.length" align-right
                    @update:model-value="setDefault" /></div>
      <div class="st-jobs">
        <div v-for="r in rows" :key="r.id" class="st-job"><b>{{ r.name }}</b><span class="st-job__note ui-one">{{ r.note }}</span>
          <label v-if="r.efforts.length" class="st-job__effort">{{ TASKS.effortShort }}
            <SelectMenu :options="r.efforts" :model-value="r.effort" :label="r.name + ' · ' + TASKS.effort" :disabled="locked" look="quiet" align-right
                        @update:model-value="setEffort(r, $event)" /></label>
          <SelectMenu class="st-job__model" :options="taskOptions" :model-value="r.value" :label="r.name" :disabled="locked" :look="r.own ? 'own' : 'quiet'" align-right
                      @update:model-value="setModel(r, $event)" />
          <Glyph v-if="locked" name="lock" class="st-job__lock" />
        </div>
      </div>
      <div class="st-block"><div class="st-block__text"><b>{{ TASKS.compact }}</b><span>{{ settings.compact_at === 'off' ? TASKS.compactOffNote : TASKS.compactNote }}</span></div>
        <span class="ui-sp"></span>
        <SelectMenu :options="compactOptions" :model-value="settings.compact_at == null ? RECOMMENDED : settings.compact_at" :label="TASKS.compact" align-right
                    @update:model-value="setCompact" /></div>
      <div class="st-note">{{ !locked ? TASKS.free : models.length ? TASKS.lockedOne : TASKS.lockedNone }}
        <button v-if="locked" type="button" class="st-link st-link--inline" @click="$emit('go-providers')">{{ TASKS.goProviders }}</button>
        <span v-if="settings.skill_search && !settings.skill_search.enabled"> {{ settings.skill_search.problem }}</span></div>
    </div>`,
};
