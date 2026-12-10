import { computed, ref } from "vue";
import ConfirmDialog from "../ConfirmDialog.js";
import Icon from "../Icon.js";
import LineRole from "./LineRole.js";
import LineTags from "./LineTags.js";
import LineTrack from "./LineTrack.js";
import PendingActions from "../PendingActions.js";
import { api, errorText } from "../../api.js";
import { LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";

const STEP = 0.09; // 进页动画里每一行比上一行晚多少秒开始

// 线库页的"列表"看法：搜索、没完的线（含待确认的新线候选和"新增一条线"）、折起来的已收的线。双击一行（或聚焦后按回车）展开，由页面决定去哪（emit open）。
// 线名旁有主线／长线／参照线标签；行尾"已经 N 章没出现"只在后端给了 absent_chapters 且到了 absent_notice 时出现（已收、长线、参照线后端给 null，不提醒）。
export default {
  components: { ConfirmDialog, Icon, LineRole, LineTags, LineTrack, PendingActions },
  props: {
    novelId: { type: String, required: true },
    lines: { type: Array, required: true }, // GET /lines
  },
  emits: ["open", "changed"],
  setup(props, { emit }) {
    const q = ref("");
    const closedOpen = ref(false);
    const adding = ref(null); // {name, role, error, busy}：新增一条线的对话框

    const kw = computed(() => q.value.trim());
    const confirmed = computed(() => props.lines.filter((l) => l.state === ""));
    // 搜线名和相关人物
    const hit = (l) => !kw.value || l.name.includes(kw.value) || l.people.some((p) => p.name.includes(kw.value));
    const candidates = computed(() => props.lines.filter((l) => l.state !== "" && hit(l)));
    const rowsOf = (open) =>
      confirmed.value
        .filter((l) => l.open === open && hit(l))
        .map((l) => ({
          ...l,
          vars: lineVars(l.serial),
          people: l.people.map((p) => p.name).join("、"),
          away: l.absent_chapters != null && l.absent_chapters >= l.absent_notice ? LINES.absent(l.absent_chapters) : "",
        }));
    const openRows = computed(() => rowsOf(true).map((r, i) => ({ ...r, delay: i * STEP })));
    const closedRows = computed(() => rowsOf(false).map((r, i) => ({ ...r, delay: (openRows.value.length + i) * STEP })));
    // 搜索时命中的已收线直接展开，不用先点开折叠
    const closedShown = computed(() => closedOpen.value || !!kw.value);

    async function addLine() {
      const form = adding.value;
      if (!form.name.trim() || form.busy) return;
      form.busy = true;
      form.error = "";
      try {
        await api("POST", `/novels/${encodeURIComponent(props.novelId)}/lines`, { name: form.name.trim(), role: form.role.trim() });
        adding.value = null;
        emit("changed");
      } catch (e) {
        form.error = errorText(e);
        form.busy = false;
      }
    }
    return { q, kw, closedOpen, closedShown, adding, openRows, closedRows, candidates, addLine, LINES };
  },
  template: `
    <div class="llist">
      <label class="lines__search"><Icon name="search" :size="18" /><input v-model="q" type="text" :placeholder="LINES.search" :aria-label="LINES.search"></label>

      <section class="lines__sec">
        <div class="lsec__head"><h2 class="lsec__title">{{ LINES.openTitle }}</h2><span class="lsec__hint">{{ LINES.count(openRows.length) }}</span></div>
        <div v-for="r in openRows" :key="r.id" class="lrow" :style="r.vars" tabindex="0" role="button" :aria-label="LINES.openRow(r.name)" @dblclick="$emit('open', r.id)" @keydown.enter.self="$emit('open', r.id)">
          <span class="lrow__main">
            <span class="lrow__head"><span class="lrow__tag" aria-hidden="true"></span><span class="lrow__name" :title="r.name">{{ r.name }}</span><LineTags :line="r" /></span>
            <span class="lrow__role">{{ r.role }}</span>
            <span class="lrow__people">{{ LINES.people(r.people) }}</span>
          </span>
          <LineTrack class="lrow__track" :nodes="r.recent_nodes" :delay="r.delay" />
          <span class="lrow__side">
            <span class="lrow__count">{{ LINES.records(r.record_count) }}</span>
            <span v-if="r.last_place" class="lrow__where">{{ LINES.recent(r.last_place.vol_no, r.last_place.chap_no) }}</span>
            <span v-if="r.away" class="lrow__away"><span class="lrow__away-dot" aria-hidden="true"></span>{{ r.away }}</span>
          </span>
        </div>
        <p v-if="!openRows.length && kw" class="lines__none">{{ LINES.noOpenMatch(kw) }}</p>

        <div v-for="c in candidates" :key="c.id" class="lcand">
          <span class="lcand__main">
            <span class="lcand__head"><span class="lcand__name" :title="c.name">{{ c.name }}</span><span class="lcand__badge">{{ LINES.candidate }}</span><LineTags :line="c" /></span>
            <LineRole class="lcand__role" :novel-id="novelId" :line-id="c.id" :value="c.role" @saved="$emit('changed')" />
            <span class="lcand__ai">{{ LINES.aiProposed }}</span>
          </span>
          <PendingActions :novel-id="novelId" :obj-id="c.id" @done="$emit('changed')" />
        </div>

        <button type="button" class="lines__add lit" @click="adding = { name: '', role: '', error: '', busy: false }"><span class="lines__plus" aria-hidden="true">＋</span>{{ LINES.add }}</button>
      </section>

      <section v-if="closedRows.length || !kw" class="lines__sec">
        <button type="button" class="lines__fold lit" :aria-expanded="closedShown" @click="closedOpen = !closedOpen">
          <Icon name="next" :size="18" :stroke="2.2" class="lines__chev" :class="{ 'lines__chev--open': closedShown }" />
          <span class="lsec__title">{{ LINES.closedTitle }}</span><span class="lsec__hint">{{ LINES.count(closedRows.length) }}</span>
        </button>
        <template v-if="closedShown">
          <div v-for="r in closedRows" :key="r.id" class="lrow lrow--closed" :style="r.vars" tabindex="0" role="button" :aria-label="LINES.openRow(r.name)" @dblclick="$emit('open', r.id)" @keydown.enter.self="$emit('open', r.id)">
            <span class="lrow__main">
              <span class="lrow__head"><span class="lrow__tag" aria-hidden="true"></span><span class="lrow__name" :title="r.name">{{ r.name }}</span><LineTags :line="r" /></span>
              <span class="lrow__role">{{ r.role }}</span>
              <span class="lrow__people">{{ LINES.people(r.people) }}</span>
            </span>
            <LineTrack class="lrow__track" :nodes="r.recent_nodes" closed :delay="r.delay" />
            <span class="lrow__side">
              <span class="lrow__count">{{ LINES.records(r.record_count) }}</span>
              <span v-if="r.last_place" class="lrow__where">{{ LINES.recent(r.last_place.vol_no, r.last_place.chap_no) }}</span>
            </span>
          </div>
        </template>
      </section>

      <ConfirmDialog v-if="adding" :title="LINES.add" :confirm-label="LINES.addOk" :busy="adding.busy || !adding.name.trim()" :error="adding.error" @confirm="addLine" @cancel="adding = null">
        <input v-model="adding.name" class="pk__in pk__in--name" type="text" :placeholder="LINES.addName" :aria-label="LINES.addName" maxlength="60" autofocus>
        <input v-model="adding.role" class="pk__in" type="text" :placeholder="LINES.addRole" :aria-label="LINES.addRole" maxlength="500">
      </ConfirmDialog>
    </div>`,
};
