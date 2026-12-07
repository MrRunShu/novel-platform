import { computed, reactive, ref } from "vue";
import AbilityPicker from "../abilities/AbilityPicker.js";
import ConfirmDialog from "../ConfirmDialog.js";
import GradeLink from "./GradeLink.js";
import InlineName from "../InlineName.js";
import PendingActions from "../PendingActions.js";
import { api, errorText } from "../../api.js";
import { CHANGE_KINDS, PERSON } from "../../labels.js";

// 状态词 -> 样式后缀（样式在 components.css 的 .pres__st--*、.pchg__k--*）；词不在表里的当"持有"
const STATUS_KEY = { 持有: "held", 待卖: "sale", 已升级: "up", 已用完: "used" };
const KIND_KEY = { 获得: "get", 使用: "use", 消耗: "spend", 变化: "turn" };
const USED_UP = "已用完";

// 人物页的"资源"：一行一件（名字、状态、说明、记录数），点开看每一次变化；用完的变灰排最后。
// 模型提的资源和资源变化是金色虚线框，由 PendingActions 采纳或拒绝；作者可以手动加资源、记变化、删。
export default {
  components: { AbilityPicker, ConfirmDialog, GradeLink, InlineName, PendingActions },
  props: {
    novelId: { type: String, required: true },
    personId: { type: String, required: true },
    resources: { type: Array, required: true }, // sheet.resources
    abilities: { type: Object, default: null }, // 整份能力与规则
    abilitiesDocId: { type: String, default: "" },
  },
  emits: ["changed"],
  setup(props, { emit }) {
    const P = PERSON.resources;
    const base = `/novels/${encodeURIComponent(props.novelId)}`;
    const opened = reactive({}); // 资源 id -> 展开了
    const error = ref("");
    const busy = ref(false);
    const resForm = ref(null); // {name, note, unit}
    const chgForm = ref(null); // {resource, kind, result, label, note, delta}
    const removing = ref(null);
    const grading = ref(""); // 正在选等级的资源 id

    const rows = computed(() => {
      const list = props.resources.map((r) => ({
        ...r,
        pending: r.state !== "",
        used: r.status === USED_UP,
        stKey: STATUS_KEY[r.status] ?? "held",
        changes: r.changes.map((c) => ({ ...c, pending: c.state !== "", kKey: KIND_KEY[c.kind] ?? "turn" })),
      }));
      return [...list.filter((r) => !r.used), ...list.filter((r) => r.used)];
    });
    const summary = computed(() => {
      const confirmed = rows.value.filter((r) => !r.pending);
      return P.hint(confirmed.filter((r) => !r.used).length, confirmed.filter((r) => r.used).length);
    });

    async function run(request) {
      busy.value = true;
      error.value = "";
      try {
        await request();
        emit("changed");
        return true;
      } catch (e) {
        error.value = errorText(e);
        return false;
      } finally {
        busy.value = false;
      }
    }
    const addResource = async () => {
      const f = resForm.value;
      if (await run(() => api("POST", `${base}/people/${encodeURIComponent(props.personId)}/resources`, { name: f.name.trim(), note: f.note.trim(), unit: f.unit.trim() }))) resForm.value = null;
    };
    const addChange = async () => {
      const f = chgForm.value;
      const body = { kind: f.kind, result: f.result.trim(), label: f.label.trim(), note: f.note.trim() };
      if (f.delta !== "" && f.delta !== null) body.delta = Number(f.delta); // 空着就是这次不记数量
      if (await run(() => api("POST", `${base}/resources/${encodeURIComponent(f.resource)}/changes`, body))) chgForm.value = null;
    };
    // 说明就地改（待确认的也能改）；清空是合法的，列表里回到显示"变化后的状态"
    // 改资源自己的名字、说明、单位：InlineName 的保存要把失败抛出来才会显示错误
    const saveResource = (r, fields) => api("PUT", `${base}/resources/${encodeURIComponent(r.id)}`, fields).then(() => emit("changed"));
    const saveChangeNote = (c, note) => api("PUT", `${base}/resource-changes/${encodeURIComponent(c.id)}`, { note }).then(() => emit("changed"));
    const dropChange = (c) => run(() => api("DELETE", `${base}/resource-changes/${encodeURIComponent(c.id)}`));
    const dropResource = async () => {
      const r = removing.value;
      if (await run(() => api("DELETE", `${base}/resources/${encodeURIComponent(r.id)}`))) removing.value = null;
    };
    // 设等级和去掉等级是同一个请求：grade_ref 给引用或 null
    const setGrade = async (r, gradeRef) => {
      if (await run(() => api("PUT", `${base}/resources/${encodeURIComponent(r.id)}`, { grade_ref: gradeRef }))) grading.value = "";
    };
    const openChange = (r) => (chgForm.value = { resource: r.id, kind: CHANGE_KINDS[0], result: "", label: "", note: "", delta: "" });
    const signed = (n) => (n > 0 ? `+${n}` : String(n));
    const toggle = (r) => (opened[r.id] = !opened[r.id]);

    return { P, CHANGE_KINDS, grading, setGrade, opened, error, busy, resForm, chgForm, removing, rows, summary, addResource, addChange, dropChange, dropResource, openChange, toggle, saveChangeNote, saveResource, signed };
  },
  template: `
    <section class="psec" :aria-label="P.title">
      <div class="psec__head"><span class="psec__title" role="heading" aria-level="2">{{ P.title }}</span><span class="psec__hint">{{ summary }}</span></div>

      <div v-for="r in rows" :key="r.id" class="prow pres" :class="{ 'pres--pending': r.pending, 'pres--used': r.used }">
        <button type="button" class="pres__head" :aria-expanded="!!opened[r.id]" @click="toggle(r)">
          <span class="pres__name" :title="r.name">{{ r.name }}</span>
          <span class="pres__st" :class="'pres__st--' + r.stKey">{{ r.status }}</span>
          <span v-if="r.amount !== undefined" class="pres__amount" :aria-label="P.amountAria(r.amount, r.unit || '')">{{ r.amount }}{{ r.unit }}</span>
          <span class="pres__note">{{ r.note }}</span>
          <span class="pres__count">{{ P.changeCount(r.changes.filter((c) => !c.pending).length) }}</span>
          <span class="pres__chev" :class="{ 'pres__chev--open': opened[r.id] }" aria-hidden="true">⌄</span>
        </button>
        <div v-if="r.pending" class="pres__ask"><span class="pres__ask-text">{{ P.pending }}</span><PendingActions :novel-id="novelId" :obj-id="r.id" @done="$emit('changed')" /></div>
        <div v-if="opened[r.id]" class="pres__body">
          <div v-if="!r.pending" class="pgrade">
            <span class="pgrade__k">{{ P.nameK }}</span>
            <span class="pgrade__v"><InlineName :value="r.name" :label="P.editName" :max="60" :save="(name) => saveResource(r, { name })"><span class="inline-name__text">{{ r.name }}</span></InlineName></span>
          </div>
          <div v-if="!r.pending" class="pgrade">
            <span class="pgrade__k">{{ P.noteK }}</span>
            <span class="pgrade__v"><InlineName :value="r.note" :label="P.editResNote" :placeholder="P.noNote" :max="500" :save="(note) => saveResource(r, { note })"><span class="inline-name__text">{{ r.note || P.noNote }}</span></InlineName></span>
          </div>
          <div v-if="!r.pending" class="pgrade">
            <span class="pgrade__k">{{ P.grade }}</span>
            <span class="pgrade__v"><GradeLink v-if="r.grade_ref" :novel-id="novelId" :abilities="abilities" :doc-id="abilitiesDocId" :grade-ref="r.grade_ref" /><span v-else class="psec__empty">{{ P.noGrade }}</span></span>
            <button v-if="grading !== r.id" type="button" class="soft-btn pgrade__btn" :disabled="busy" @click="grading = r.id">{{ r.grade_ref ? P.changeGrade : P.setGrade }}</button>
            <button v-if="r.grade_ref && grading !== r.id" type="button" class="soft-btn pgrade__btn" :disabled="busy" @click="setGrade(r, null)">{{ P.clearGrade }}</button>
          </div>
          <div v-if="grading === r.id" class="pgrade__pick">
            <AbilityPicker :novel-id="novelId" applies="thing" @pick="setGrade(r, $event.ref)" />
            <div class="pform__foot"><button type="button" class="soft-btn" :disabled="busy" @click="grading = ''">{{ P.cancel }}</button></div>
          </div>
          <div v-for="c in r.changes" :key="c.id" class="pchg" :class="{ 'pchg--pending': c.pending }">
            <span class="pchg__k" :class="'pchg__k--' + c.kKey">{{ c.kind }}</span>
            <span v-if="c.label" class="pchg__at" :title="c.label">{{ c.label }}</span>
            <span v-if="c.delta !== undefined" class="pchg__delta">{{ signed(c.delta) }}{{ r.unit }}</span>
            <InlineName class="pchg__text" :value="c.note" :label="P.editNote" :placeholder="c.result" :max="500" :save="(note) => saveChangeNote(c, note)"><span class="inline-name__text">{{ c.note || c.result }}</span></InlineName>
            <PendingActions v-if="c.pending" :novel-id="novelId" :obj-id="c.id" @done="$emit('changed')" />
            <button v-else type="button" class="pchg__x" :aria-label="P.removeChange" :title="P.removeChange" :disabled="busy" @click="dropChange(c)">×</button>
          </div>
          <p v-if="!r.changes.length" class="psec__empty">{{ P.noChange }}</p>
          <form v-if="chgForm && chgForm.resource === r.id" class="pform" @submit.prevent="addChange">
            <label class="pform__row"><span class="pform__k">{{ P.kind }}</span>
              <span class="pform__opts"><button v-for="k in CHANGE_KINDS" :key="k" type="button" class="pform__opt" :class="{ 'pform__opt--on': chgForm.kind === k }" @click="chgForm.kind = k">{{ k }}</button></span></label>
            <label class="pform__row"><span class="pform__k">{{ P.result }}</span><input v-model="chgForm.result" type="text" class="pform__input" :placeholder="P.resultHolder" :aria-label="P.result" maxlength="60"></label>
            <label class="pform__row"><span class="pform__k">{{ P.chapter }}</span><input v-model="chgForm.label" type="text" class="pform__input" :aria-label="P.chapter" maxlength="60"></label>
            <label class="pform__row"><span class="pform__k">{{ P.delta }}</span><input v-model="chgForm.delta" type="number" step="any" class="pform__input" :placeholder="P.deltaHolder" :aria-label="P.delta"></label>
            <label class="pform__row"><span class="pform__k">{{ P.changeNote }}</span><input v-model="chgForm.note" type="text" class="pform__input" :aria-label="P.changeNote" maxlength="500"></label>
            <div class="pform__foot"><button type="button" class="soft-btn" :disabled="busy" @click="chgForm = null">{{ P.cancel }}</button><button type="submit" class="soft-btn soft-btn--deep" :disabled="busy">{{ P.save }}</button></div>
          </form>
          <div v-else-if="!r.pending" class="pres__foot">
            <button type="button" class="psec__add psec__add--inline" @click="openChange(r)">{{ P.addChange }}</button>
            <button type="button" class="soft-btn soft-btn--warm pres__del" @click="removing = r">{{ P.remove }}</button>
          </div>
        </div>
      </div>
      <p v-if="!rows.length && !resForm" class="psec__empty">{{ P.empty }}</p>

      <form v-if="resForm" class="pform" @submit.prevent="addResource">
        <label class="pform__row"><span class="pform__k">{{ P.name }}</span><input v-model="resForm.name" type="text" class="pform__input" :aria-label="P.name" maxlength="60" required></label>
        <label class="pform__row"><span class="pform__k">{{ P.note }}</span><input v-model="resForm.note" type="text" class="pform__input" :aria-label="P.note" maxlength="500"></label>
        <label class="pform__row"><span class="pform__k">{{ P.unit }}</span><input v-model="resForm.unit" type="text" class="pform__input" :placeholder="P.unitHolder" :aria-label="P.unit" maxlength="10"></label>
        <div class="pform__foot"><button type="button" class="soft-btn" :disabled="busy" @click="resForm = null">{{ P.cancel }}</button><button type="submit" class="soft-btn soft-btn--deep" :disabled="busy">{{ P.save }}</button></div>
      </form>
      <button v-else type="button" class="psec__add" @click="resForm = { name: '', note: '', unit: '' }">{{ P.add }}</button>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>

      <ConfirmDialog v-if="removing" :title="P.removeAsk" :message="P.removeBody" warm :confirm-label="P.removeOk" :busy="busy" :error="error" @confirm="dropResource" @cancel="removing = null" />
    </section>`,
};
