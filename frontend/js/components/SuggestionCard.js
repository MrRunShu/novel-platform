import { computed, nextTick, ref } from "vue";
import { errorText } from "../api.js";
import { CHAT_SESSIONS, DIRECTIONS, LABELS, LINES } from "../labels.js";
import DirectionCards from "./directions/DirectionCards.js";
import LineRole from "./lines/LineRole.js";
import { refreshSuggestions } from "../stores/chat.js";

// 聊天里的建议卡：AI 规划完摆给作者看的一张小卡（卡名、一句话、每章一行、终点、采纳 / 拒绝）。
// item 是 GET …/suggestions 的一项加 phase：pending / accepted / rejected。动作由上层给（accept、reject(reason)、undo），
// item 也可以是别的待采纳的东西（能力与规则的修改）：给 name 就不套《》，给 points 就列要点，没有 chapters。
// 按 item.kind 变样子：card（默认）是待采纳的卡，outline 是写好等采纳的卷纲（名字、一句话、各节标题、选定的方向，没有"撤销拒绝"），
// directions 是 AI 提的三个方向，换成三张方向卡（DirectionCards，动作是 pick、clear，不是采纳、拒绝）。
// lines 是聊天里提的、挂在这张卡上等确认的一条新线（名字、作用、"已挂到这张卡"）：拒绝不问原因，采纳后那一行旁边是"去重新规划"（canReplan 才有）。
// mainline 是卷页主线流程起草好、停在审稿的稿（线名、作用、每个节点的目标）：按钮是"看这条线"（emit open，上层弹出线页面）和"采纳"，
// 没有拒绝（不满意就在聊天里说，canRevise 时下面一行小字提示）。phase 是 old 时是改稿前的旧版（卡头标「旧版」、默认收起）。
// actionable 为假：卡照常画，但不画采纳、拒绝、「看这条线」这些按钮（别的页面上的流程稿，按钮只在流程自己的页面）。
// locked 为真：按钮还在，但点不了（聊天里正在回复）。
// 返回的承诺失败时这里显示原因。拒绝先在卡里原地展开一个"哪里不满意"输入框，确认了才真的拒绝。
// 卡头右边有"收起／展开"：待采纳的卡默认展开，采纳、拒绝后聊天里留下的那一行（phase 不是 pending）默认收起，收起时只剩卡头和一行摘要。
// 展开状态只在这张卡自己身上（页面会话里），不存后端。undone 为真：这一行记的采纳／拒绝已经被撤销，只作历史，不再有按钮。
export default {
  components: { DirectionCards, LineRole },
  props: {
    item: { type: Object, required: true },
    accept: { type: Function, required: true },
    reject: { type: Function, required: true },
    undo: { type: Function, required: true },
    pick: { type: Function, default: null },
    clear: { type: Function, default: null },
    canReplan: Boolean,
    novelId: { type: String, default: "" }, // lines 的作用就地改要用
    undone: Boolean,
    actionable: { type: Boolean, default: true },
    locked: Boolean,
  },
  emits: ["replan", "open"],
  setup(props) {
    const asking = ref(false);
    const reason = ref("");
    const busy = ref(false);
    const error = ref("");
    const planning = ref(false); // 采纳一张还没有章的点子卡：此时才规划，要等一会
    const live = computed(() => props.item.phase === "pending");
    const open = ref(live.value);
    // 展开后聊天区会跟随滚到最底，长卡的卡头被顶出去：展开后把这张卡的顶部带回可见处
    function toggle(event) {
      const card = event.currentTarget.closest(".sug");
      open.value = !open.value;
      if (open.value) nextTick(() => card.scrollIntoView({ block: "start" }));
    }
    const status = computed(() => {
      if (props.undone) return LABELS.suggest.undone;
      return { accepted: LABELS.suggest.adoptedTag, rejected: LABELS.suggest.rejectedTag, old: LABELS.suggest.oldTag }[props.item.phase] ?? "";
    });
    // 收起时的一行：几章、终点；没有章的（点子卡、线）用它的一句话
    const summary = computed(() => {
      const { chapters, points, endpoint, one_line: oneLine } = props.item;
      const L = LABELS.suggest;
      const count = props.item.kind === "mainline" ? L.nodeCount : L.pointCount;
      const parts = [chapters?.length ? L.chapterCount(chapters.length) : "", points?.length ? count(points.length) : "", endpoint ? L.endpoint(endpoint) : "", chapters?.length ? "" : oneLine];
      return parts.filter(Boolean).join(" · ");
    });
    async function run(action) {
      busy.value = true;
      error.value = "";
      try {
        await action();
        asking.value = false;
        reason.value = "";
      } catch (e) {
        error.value = errorText(e);
      } finally {
        busy.value = false;
      }
    }
    return {
      live, open, toggle, status, summary,
      L: LABELS.suggest, SL: LINES.suggestLine, reviseHint: CHAT_SESSIONS.flowReviseHint, D: DIRECTIONS, planningText: LABELS.planning, asking, reason, busy, error, planning,
      onAccept: () => {
        planning.value = !!props.item.chapters && !props.item.chapters.length;
        return run(() => props.accept(props.item)).finally(() => (planning.value = false));
      },
      onReject: () => run(() => props.reject(props.item, reason.value)),
      refresh: refreshSuggestions, // 作用改了：建议项从库里重取，这里手里的一份（采纳后也要显示的）才跟上
      onUndo: () => run(() => props.undo(props.item)),
      cancel: () => {
        asking.value = false;
        reason.value = "";
      },
    };
  },
  template: `
    <DirectionCards v-if="item.kind === 'directions'" :options="item.options" :target="item.target" :pick="(i) => pick(item, i)" :clear="() => clear(item)" />
    <section v-else class="sug" :class="{ 'sug--ok': item.phase === 'accepted' || item.phase === 'rejected' }" :aria-label="L.tag">
      <div class="sug__head">
        <span class="serif sug__name">{{ item.kind === 'outline' ? D.outlineName : item.name || '《' + item.title + '》' }}</span><span class="pill-tag pill-tag--osm">{{ L.tag }}</span><span v-if="status" class="pill-tag">{{ status }}</span>
        <span class="sug__head-end">
          <button v-if="item.phase === 'rejected' && item.state === 'new' && !undone" type="button" class="sug__link" :disabled="busy" @click="onUndo">{{ L.undo }}</button>
          <button type="button" class="sug__link" :aria-expanded="open" @click="toggle">{{ open ? L.collapse : L.expand }}</button>
        </span>
      </div>
      <p v-if="!open" class="sug__sum">{{ summary }}</p>
      <template v-else>
      <LineRole v-if="item.kind === 'lines' && item.phase !== 'accepted'" class="serif sug__core" :novel-id="novelId" :line-id="item.key" :value="item.one_line" @saved="refresh" />
      <p v-else class="serif sug__core">{{ item.state === 'replan' ? L.replanned : item.one_line }}</p>
      <ul v-if="item.points?.length" class="sug__chapters">
        <li v-for="(point, i) in item.points" :key="i">{{ point }}</li>
      </ul>
      <ul v-if="item.chapters?.length" class="sug__chapters">
        <li v-for="(task, i) in item.chapters" :key="i"><b>{{ L.chapterNo(i + 1) }}</b>{{ task }}</li>
      </ul>
      <span v-if="item.endpoint" class="sug__end">{{ L.endpoint(item.endpoint) }}</span>
      <span v-if="item.direction" class="sug__end">{{ D.direction(item.direction.title) }}</span>
      <span v-if="item.kind === 'lines'" class="sug__end">{{ SL.attached }}</span>
      <div v-if="item.phase === 'accepted' && !undone" class="sug__ok">{{ item.kind === 'lines' ? SL.adopted : L.adopted }}<button v-if="item.kind === 'lines' && canReplan" type="button" class="soft-btn sug__go" @click="$emit('replan')">{{ SL.replan }}</button></div>
      <div v-else-if="planning" class="sug__ok sug__plan" role="status">{{ planningText }}</div>
      <template v-else-if="live && actionable && item.kind === 'mainline'">
        <div class="sug__btns">
          <button type="button" class="soft-btn" :disabled="busy || locked" @click="$emit('open')">{{ L.openLine }}</button>
          <button type="button" class="soft-btn soft-btn--deep" :disabled="busy || locked" @click="onAccept">{{ L.accept }}</button>
        </div>
        <span v-if="item.canRevise" class="flowsave__hint">{{ reviseHint }}</span>
      </template>
      <div v-else-if="live && actionable && !asking" class="sug__btns">
        <button type="button" class="soft-btn soft-btn--deep" :disabled="busy" @click="onAccept">{{ L.accept }}</button>
        <button type="button" class="soft-btn" :disabled="busy" @click="item.kind === 'lines' ? onReject() : (asking = true)">{{ L.reject }}</button>
      </div>
      <div v-else-if="live && actionable" class="sug__ask">
        <label class="sug__ask-t" :for="'sug-' + (item.key ?? item.card_id)">{{ L.askReason }}</label>
        <textarea :id="'sug-' + (item.key ?? item.card_id)" v-model="reason" rows="2" class="sug__ask-in" :placeholder="L.reasonHint" maxlength="1000"></textarea>
        <div class="sug__btns sug__btns--end">
          <button type="button" class="soft-btn" :disabled="busy" @click="cancel">{{ L.cancel }}</button>
          <button type="button" class="soft-btn soft-btn--deep" :disabled="busy" @click="onReject">{{ L.reject }}</button>
        </div>
      </div>
      </template>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </section>`,
};
