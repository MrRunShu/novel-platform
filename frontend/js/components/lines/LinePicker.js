import { computed, ref } from "vue";
import ConfirmDialog from "../ConfirmDialog.js";
import LineTags from "./LineTags.js";
import { api, errorText } from "../../api.js";
import { LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";

const NEW = "__new";

// 对一条线或它的一条记录做"选一个去处"的几件事共用的对话框：相撞、汇流、开启新线、合并到另一条线、移到别的线。
// 相撞和汇流都是"给这条记录再挂一条线"，挂的那一行带上 relation（clash / merge），在那条线上是一个普通节点。
// 它们都是"选一个东西，再调一次接口"，只差选什么、调哪个接口，所以一张配置表（mode）加一个对话框，不是五个对话框。
// record 是被操作的记录（合并到另一条线时没有）；lines 是线库里已确认的线（含当前这条，这里按各模式的规则筛）。
export default {
  components: { ConfirmDialog, LineTags },
  props: {
    novelId: { type: String, required: true },
    mode: { type: String, required: true }, // clash | join | spawn | merge | move
    line: { type: Object, required: true }, // 当前线（read_line 的结果）
    record: { type: Object, default: null },
    lines: { type: Array, required: true },
  },
  emits: ["done", "cancel"],
  setup(props, { emit }) {
    const text = LINES.pick[props.mode];
    const sel = ref("");
    const name = ref("");
    const role = ref("");
    const busy = ref(false);
    const error = ref("");

    const base = `/novels/${encodeURIComponent(props.novelId)}`;
    // 只给线 id：关系、收了什么后端沿用各行现有的
    const entries = () => props.record.entries.map((e) => ({ line_id: e.line_id }));
    // 移到别的线：这一行收了什么跟着搬过去（新挂的线上原来没有这一行，不写就会变成不收）
    const moved = () => {
      const mine = props.record.entries.find((e) => e.line_id === props.line.id);
      const carry = { line_id: sel.value, closes_seed_id: mine?.closes_seed?.id ?? null, closes_line: !!mine?.closes_line };
      return entries().map((e) => (e.line_id === props.line.id ? carry : e));
    };

    // 选项：线（排除当前这条，和这条记录已经属于的线）
    const taken = new Set(props.record ? props.record.entries.map((e) => e.line_id) : [props.line.id]);
    const others = props.lines.filter((l) => l.state === "" && !taken.has(l.id));
    const options = computed(() => {
      const list = others.map((l) => ({ value: l.id, label: l.name, vars: lineVars(l.serial), line: l }));
      return props.mode === "spawn" ? [{ value: NEW, label: LINES.pick.newLine, dashed: true }, ...list] : list;
    });
    const target = computed(() => others.find((l) => l.id === sel.value));
    const ready = computed(() => (props.mode === "spawn" && sel.value === NEW ? !!name.value.trim() : !!sel.value));

    const requests = {
      clash: () => api("PUT", `${base}/records/${props.record.id}/entries`, { entries: [...entries(), { line_id: sel.value, relation: "clash" }] }),
      join: () => api("PUT", `${base}/records/${props.record.id}/entries`, { entries: [...entries(), { line_id: sel.value, relation: "merge" }] }),
      move: () => api("PUT", `${base}/records/${props.record.id}/entries`, { entries: moved() }),
      spawn: () =>
        api("POST", `${base}/records/${props.record.id}/spawn`, sel.value === NEW ? { name: name.value.trim(), role: role.value.trim() } : { line_id: sel.value }),
      merge: () => api("POST", `${base}/lines/${props.line.id}/merge`, { into: sel.value }),
    };
    async function submit() {
      if (!ready.value || busy.value) return;
      busy.value = true;
      error.value = "";
      try {
        await requests[props.mode]();
        emit("done", props.mode === "merge" ? sel.value : null); // 合并后这条线没了，父组件要去看合并到的那条
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }

    const title = typeof text.title === "function" ? text.title(props.line.name) : text.title;
    const ask = typeof text.ask === "function" ? text.ask(props.line.name) : text.ask;
    const preview = computed(() => (props.mode === "merge" && target.value ? LINES.pick.mergePreview(target.value.name, target.value.record_count + props.line.record_count) : ""));
    const quote = props.record ? `${props.record.label || ""}：「${props.record.text}」` : `「${props.line.name}」：${props.line.role}（${LINES.records(props.line.record_count)}）`;
    return { text, title, ask, sel, name, role, busy, error, options, ready, preview, quote, submit, NEW, LINES };
  },
  template: `
    <ConfirmDialog :title="title" :message="ask" :confirm-label="text.ok" :busy="busy || !ready" :error="error" @confirm="submit" @cancel="$emit('cancel')">
      <p class="pk__quote">{{ quote }}</p>
      <div class="pk__opts" role="listbox" :aria-label="title">
        <button v-for="o in options" :key="o.value" type="button" role="option" class="pk__opt" :class="{ 'pk__opt--on': sel === o.value }" :aria-selected="sel === o.value" :style="o.vars" @click="sel = o.value">
          <span class="pk__tag" :class="{ 'pk__tag--new': o.dashed }"></span><span class="pk__name" :title="o.label">{{ o.label }}</span><LineTags v-if="o.line" :line="o.line" /><span class="pk__check">✓</span>
        </button>
      </div>
      <template v-if="mode === 'spawn' && sel === NEW">
        <input v-model="name" class="pk__in pk__in--name" type="text" :placeholder="LINES.pick.newName" :aria-label="LINES.pick.newName" maxlength="60">
        <input v-model="role" class="pk__in" type="text" :placeholder="LINES.pick.newRole" :aria-label="LINES.pick.newRole" maxlength="500">
      </template>
      <p v-if="preview" class="pk__preview">{{ preview }}</p>
    </ConfirmDialog>`,
};
