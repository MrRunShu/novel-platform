import { computed, nextTick, ref, watch } from "vue";
import ConfirmDialog from "../ConfirmDialog.js";
import InlineName from "../InlineName.js";
import LineTags from "./LineTags.js";
import LineAxis from "./LineAxis.js";
import LinePicker from "./LinePicker.js";
import LineRecords from "./LineRecords.js";
import NodeMarks, { cleanPlants, closesForApi, closesOf, marksReady } from "./NodeMarks.js";
import PopMenu from "../PopMenu.js";
import { api, errorText } from "../../api.js";
import { LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";
import { linePoints } from "../../lines/linePoints.js";
import { setQuote } from "../../stores/chat.js";

// 展开的一条线（线库页里双击一行进来，在同一个内容组件里）：纲块（线名和作用就地改，引用、⋯）、轨迹、记录。
// 轨迹和记录画的是同一份"点"（lines/linePoints.js）：记录、挂在这条线上的节点（GET /lines/{id} 的 nodes，和节拍表同一批数据；要改去节拍表），
// 看稿时再加这次的草稿节点 draft（卷页主线流程停在审稿时的 preview，不在库里）。points 只算一次，picked 是点的下标。
// readonly 用于弹层看稿（LineSheet），只看不改：没有任何改线、改记录、跳转的入口。
// 对线的所有改动都在这里调接口，改完 emit changed 让页面重新取；去别的线 / 回列表由页面决定（open-line、back）。
export default {
  components: { ConfirmDialog, InlineName, LineAxis, LineTags, LinePicker, LineRecords, NodeMarks, PopMenu },
  props: {
    novelId: { type: String, required: true },
    line: { type: Object, required: true }, // GET /lines/{id}
    people: { type: Array, default: () => [] }, // 相关人物（列表接口才有）
    lines: { type: Array, required: true }, // 线库里的全部线：选"合并到哪条"、汇流的拼色要用
    draft: { type: Object, default: null }, // 看稿时这次的草稿（流程 preview：{volume, nodes}），排在已确认的计划节点后面
    readonly: Boolean,
  },
  emits: ["changed", "open-line", "back"],
  setup(props, { emit }) {
    const view = ref("list");
    const picked = ref(-1); // 点中了哪个点（points 的下标）
    const picker = ref(null); // {mode, record}
    const dropping = ref(null); // 要删的记录；删线用 removing
    const marking = ref(null); // 正在改「埋下／收了…」的记录：{record, value}，value 是 NodeMarks 的值
    const markBusy = ref(false);
    const markError = ref("");
    const removing = ref(false);
    const busy = ref(false);
    const error = ref("");

    // 换一条线，轨迹上点着的、竖线视图不带过去
    watch(
      () => props.line.id,
      () => {
        view.value = "list";
        picked.value = -1;
      },
    );

    const base = () => `/novels/${encodeURIComponent(props.novelId)}`;
    const closed = computed(() => !props.line.open);
    const counts = computed(() => {
      const ok = props.line.records.filter((r) => r.state === "");
      const plants = ok.reduce((sum, r) => sum + r.plants.length, 0);
      const closes = ok.filter((r) => r.closes_seed).length;
      return { text: LINES.stat(props.line.open, ok.length, plants, closes), pending: props.line.records.length - ok.length, ok: ok.length };
    });
    const serials = computed(() => Object.fromEntries(props.lines.map((l) => [l.id, l.serial])));
    const peopleText = computed(() => props.people.map((p) => p.name).join("、"));
    const points = computed(() => linePoints(props.line.records, props.line.nodes ?? [], props.draft));
    const planCount = computed(() => points.value.filter((p) => p.state === "plan").length);

    const saveField = (field) => async (value) => {
      await api("PUT", `${base()}/lines/${encodeURIComponent(props.line.id)}`, { [field]: value });
      emit("changed");
    };
    const saveName = saveField("name");
    const saveRole = saveField("role");
    // 线的属性：三个开关（设成主线时后端会清掉别的线的主线）和三段文字，一律走 PUT /lines/{id}
    const flags = computed(() => [
      { field: "is_main", label: LINES.props.main, tip: LINES.props.mainTip, on: props.line.is_main },
      { field: "is_long", label: LINES.props.long, tip: LINES.props.longTip, on: props.line.is_long },
      { field: "is_reference", label: LINES.props.reference, tip: LINES.props.referenceTip, on: props.line.is_reference },
    ]);
    const texts = [
      { field: "main_impact", label: LINES.props.impact, holder: LINES.props.impactHolder, save: saveField("main_impact") },
      { field: "planned_clash", label: LINES.props.clash, holder: LINES.props.clashHolder, save: saveField("planned_clash") },
      { field: "people_note", label: LINES.props.people, holder: LINES.props.peopleHolder, save: saveField("people_note") },
    ];
    async function toggleFlag(f) {
      error.value = "";
      try {
        await saveField(f.field)(!f.on);
      } catch (e) {
        error.value = errorText(e);
      }
    }
    const quote = () => setQuote({ ref: `line:${props.line.id}`, text: `${LINES.line} · ${props.line.name}${props.line.role ? `：${props.line.role}` : ""}` });

    async function guarded(work) {
      busy.value = true;
      error.value = "";
      try {
        await work();
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
        removing.value = false;
        dropping.value = null;
      }
    }
    const removeLine = () =>
      guarded(async () => {
        await api("DELETE", `${base()}/lines/${encodeURIComponent(props.line.id)}`);
        emit("changed");
        emit("back");
      });
    const dropRecord = () =>
      guarded(async () => {
        await api("DELETE", `${base()}/records/${encodeURIComponent(dropping.value.id)}?line=${encodeURIComponent(props.line.id)}`);
        emit("changed");
      });

    // 记录的菜单：改动类的先问去处，删掉要确认，「埋下／收了…」弹 NodeMarks
    function act(type, record) {
      if (type === "drop") dropping.value = record;
      else if (type === "marks") openMarks(record);
      else picker.value = { mode: type, record };
    }
    function openMarks(record) {
      markError.value = "";
      marking.value = { record, value: { plants: record.plants.map((p) => ({ ...p })), closes: closesOf(record) } };
    }
    const loadSeeds = () => api("GET", `${base()}/seeds?status=planted`);
    // 两个属性一次存：只调一次 PUT …/marks，失败时弹层留着、原因写在里面
    async function saveMarks() {
      const { record, value } = marking.value;
      if (!marksReady(value) || markBusy.value) return;
      markBusy.value = true;
      markError.value = "";
      try {
        const body = { line_id: props.line.id, plants: cleanPlants(value.plants), closes: closesForApi(value.closes) };
        await api("PUT", `${base()}/records/${encodeURIComponent(record.id)}/marks`, body);
        marking.value = null;
        emit("changed");
      } catch (e) {
        markError.value = errorText(e);
      } finally {
        markBusy.value = false;
      }
    }
    function pickerDone(openLine) {
      picker.value = null;
      if (openLine) emit("open-line", openLine); // 合并到另一条线：这条线没了，去看合并到的那条
      else emit("changed");
    }

    // 点轨迹上的点：下面那一项高亮并滚到眼前
    async function pickDot(i) {
      picked.value = picked.value === i ? -1 : i;
      await nextTick();
      document.querySelector(`[data-rec="${i}"]`)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }
    const toggleView = () => (view.value = view.value === "list" ? "line" : "list");

    return {
      view, picked, picker, dropping, removing, busy, error, closed, counts, serials, peopleText, vars: computed(() => lineVars(props.line.serial)),
      saveName, saveRole, flags, texts, toggleFlag, quote, removeLine, dropRecord, act, pickerDone, pickDot, toggleView, LINES,
      marking, markBusy, markError, saveMarks, loadSeeds, marksReady,
      points, planCount,
    };
  },
  template: `
    <div class="ldetail" :style="vars">
      <section class="lblock">
        <span class="lblock__bar" aria-hidden="true"></span>
        <div class="lblock__top">
          <span class="lblock__kick">{{ LINES.line }}</span>
          <span v-if="!readonly" class="lblock__acts">
            <button type="button" class="soft-btn soft-btn--bold" @click="quote">{{ LINES.quote }}</button>
            <PopMenu align="right" :width="230" down menu>
              <template #trigger="{ toggle, open }">
                <button type="button" class="soft-btn lblock__more" aria-haspopup="menu" :aria-expanded="open" :aria-label="LINES.more" @click="toggle">⋯</button>
              </template>
              <template #default="{ close }">
                <button type="button" role="menuitem" class="pop__item pop__item--tall pop__item--stack" @click="close(); picker = { mode: 'merge', record: null }">{{ LINES.merge }}<span class="pop__hint">{{ LINES.mergeHint }}</span></button>
                <span class="pop__sep"></span>
                <button type="button" role="menuitem" class="pop__item pop__item--tall pop__item--stack pop__item--delete" @click="close(); removing = true">{{ LINES.remove }}<span class="pop__hint">{{ LINES.removeHint }}</span></button>
              </template>
            </PopMenu>
          </span>
        </div>
        <h1 class="lblock__name">
          <span v-if="readonly" class="inline-name__text">{{ line.name }}</span>
          <InlineName v-else :value="line.name" :label="LINES.editName" :max="60" :save="saveName"><span class="inline-name__text">{{ line.name }}</span></InlineName>
          <LineTags :line="line" />
        </h1>
        <p class="lblock__role"><span class="lblock__role-label">{{ LINES.role }}</span>
          <span v-if="readonly" class="inline-name__text lblock__role-text">{{ line.role || '—' }}</span>
          <InlineName v-else :value="line.role" :label="LINES.editRole" :max="500" :save="saveRole"><span class="inline-name__text lblock__role-text">{{ line.role || '—' }}</span></InlineName>
        </p>
        <p v-if="line.is_reference" class="lblock__ref">{{ LINES.props.referenceNote }}</p>
        <div class="lprops">
          <div class="lprops__flags" role="group" :aria-label="LINES.props.flags">
            <template v-if="readonly"><span v-for="f in flags" :key="f.field" class="lflag lflag--static" :class="{ 'lflag--on': f.on }" :title="f.tip">{{ f.label }}</span></template>
            <button v-else v-for="f in flags" :key="f.field" type="button" class="lflag" :class="{ 'lflag--on': f.on }" :aria-pressed="f.on" :title="f.tip" @click="toggleFlag(f)">{{ f.label }}</button>
          </div>
          <p v-for="t in (line.is_main ? [] : texts)" :key="t.field" class="lprops__row"><span class="lprops__k">{{ t.label }}</span>
            <span v-if="readonly" class="inline-name__text lprops__v" :class="{ 'lprops__v--empty': !line[t.field] }">{{ line[t.field] || '—' }}</span>
            <InlineName v-else :value="line[t.field]" :label="t.label" :placeholder="t.holder" :max="500" :save="t.save"><span class="inline-name__text lprops__v" :class="{ 'lprops__v--empty': !line[t.field] }">{{ line[t.field] || t.holder }}</span></InlineName>
          </p>
        </div>
        <div class="lblock__stat">
          <span>{{ counts.text }}</span>
          <span>{{ LINES.people(peopleText) }}</span>
          <span v-for="o in line.opened_by || []" :key="o.line_id">{{ LINES.openedByPre }} <template v-if="readonly">{{ o.line_name }}</template><button v-else type="button" class="lkb" @click="$emit('open-line', o.line_id)">{{ o.line_name }}</button> {{ LINES.openedBy }}</span>
        </div>
      </section>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>

      <section v-if="points.length" class="lsec">
        <div class="lsec__head"><h2 class="lsec__title">{{ LINES.axis }}</h2><span class="lsec__hint">{{ LINES.axisHint }}</span></div>
        <LineAxis :points="points" :picked="picked" :closed="closed" @pick="pickDot" @toggle="toggleView" />
      </section>

      <section class="lsec">
        <div class="lsec__head lsec__head--between">
          <span class="lsec__lead"><h2 class="lsec__title">{{ LINES.recordsTitle }}</h2><span class="lsec__hint">{{ LINES.recSummary(counts.ok, counts.pending, planCount) }}</span></span>
          <span class="seg" role="group" :aria-label="LINES.view">
            <button type="button" class="seg__btn" :class="{ 'seg__btn--on': view === 'list' }" :aria-pressed="view === 'list'" @click="view = 'list'">{{ LINES.viewList }}</button>
            <button type="button" class="seg__btn" :class="{ 'seg__btn--on': view === 'line' }" :aria-pressed="view === 'line'" @click="view = 'line'">{{ LINES.viewLine }}</button>
          </span>
        </div>
        <LineRecords :novel-id="novelId" :line="line" :points="points" :readonly="readonly" :view="view" :picked="picked" :closed="closed" :serials="serials" @act="act" @open-line="$emit('open-line', $event)" @changed="$emit('changed')" />
      </section>

      <LinePicker v-if="picker" :novel-id="novelId" :mode="picker.mode" :line="line" :record="picker.record" :lines="lines" @done="pickerDone" @cancel="picker = null" />
      <ConfirmDialog v-if="marking" :title="LINES.nodeMarks.title" :message="(marking.record.label ? marking.record.label + '：' : '') + '「' + marking.record.text + '」'" :confirm-label="LINES.nodeMarks.ok" :busy="markBusy || !marksReady(marking.value)" :error="markError" @confirm="saveMarks" @cancel="marking = null">
        <NodeMarks v-model="marking.value" :load-seeds="loadSeeds" />
      </ConfirmDialog>
      <ConfirmDialog v-if="removing" :title="LINES.removeAsk" :message="LINES.removeBody" warm :confirm-label="LINES.removeOk" :busy="busy" @confirm="removeLine" @cancel="removing = false" />
      <ConfirmDialog v-if="dropping" :title="LINES.dropAsk" :message="LINES.dropBody" warm :confirm-label="LINES.drop" :busy="busy" @confirm="dropRecord" @cancel="dropping = null" />
    </div>`,
};
