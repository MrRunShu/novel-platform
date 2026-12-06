import { computed, ref, watch } from "vue";
import ErrorNotice from "../ErrorNotice.js";
import LineTags from "./LineTags.js";
import { api, errorText } from "../../api.js";
import { LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";

const DEFAULT_PICKED = 6; // 默认只看前几条没完的线，再多表就太乱
const CELL_RECORDS = 3; // 一格最多列几条记录，多的写"还有 N 条"
const LINE_COL = 170; // 线名那一列的宽，px
const STAGE_COL = 150; // 每个阶段列的最小宽，px

// 线库页的"阶段"看法：竖着线、横着阶段，每格是这条线在这一段里的记录原文（后端已把每条截到 34 字加省略号）。
// 阶段怎么分由后端（GET /lines/stages）定：前面已写完的卷合成一列"前面的卷"，点开再按卷展开；当前卷每 5 张卡一段。
// 上排线名是开关，默认选前 6 条没完的线；相撞、汇流写在对应格子里。不含参照线和待确认的记录。表宽时在框内横向滚动。
export default {
  components: { ErrorNotice, LineTags },
  props: {
    novelId: { type: String, required: true },
    tick: { type: Number, default: 0 }, // 页面里别处改了数据（聊天、采纳）就加一，这里重取
  },
  setup(props) {
    const data = ref(null);
    const error = ref("");
    const picked = ref(null); // Set<线 id>；null 是还没取到数据、没定默认
    const expanded = ref(false); // "前面的卷"是不是已按卷展开
    let loadId = 0;

    async function load() {
      const mine = ++loadId;
      error.value = "";
      try {
        const got = await api("GET", `/novels/${encodeURIComponent(props.novelId)}/lines/stages`);
        if (mine !== loadId) return;
        data.value = got;
        const open = got.rows.filter((r) => r.open);
        const known = new Set(got.rows.map((r) => r.line_id));
        picked.value = picked.value ? new Set([...picked.value].filter((id) => known.has(id))) : new Set(open.slice(0, DEFAULT_PICKED).map((r) => r.line_id));
      } catch (e) {
        if (mine === loadId) error.value = errorText(e);
      }
    }
    watch(() => [props.novelId, props.tick], load, { immediate: true });
    watch(
      () => props.novelId,
      () => {
        data.value = picked.value = null;
        expanded.value = false;
      },
    );

    const openRows = computed(() => (data.value?.rows ?? []).filter((r) => r.open).map((r) => ({ ...r, vars: lineVars(r.serial) })));
    const toggle = (id) => {
      const next = new Set(picked.value);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      picked.value = next;
    };

    // 显示的列：展开了就把"前面的卷"换成它的每一卷，每列带"取这一行的哪一格"
    const columns = computed(() => {
      const out = [];
      (data.value?.columns ?? []).forEach((col, i) => {
        if (col.kind === "earlier" && expanded.value) {
          col.children.forEach((child, j) => out.push({ key: `e${j}`, label: child.label, sub: "", first: j === 0, cell: (row) => row.child_cells[j] }));
        } else if (col.kind === "earlier") {
          out.push({ key: "earlier", label: LINES.stages.earlier, sub: LINES.stages.earlierSub, fold: true, cell: (row) => row.cells[i] });
        } else {
          out.push({ key: `c${i}`, label: col.label, sub: "", cell: (row) => row.cells[i] });
        }
      });
      return out;
    });

    const relationText = (rel) => {
      const s = LINES.stages;
      const out = rel.direction === "out";
      if (rel.relation === "clash") return (out ? s.clash : s.clashed)(rel.line_name);
      if (rel.relation === "merge") return (out ? s.merge : s.merged)(rel.line_name);
      return "";
    };
    // 一格要画的东西：前几条记录原文，加相撞／汇流的说明（同一句只写一次）
    function cellOf(row, col) {
      const records = col.cell(row) ?? [];
      const notes = [...new Set(records.flatMap((r) => r.related.map(relationText)).filter(Boolean))];
      return {
        records: records.slice(0, CELL_RECORDS),
        more: Math.max(0, records.length - CELL_RECORDS),
        notes,
      };
    }
    const rows = computed(() =>
      openRows.value
        .filter((r) => picked.value?.has(r.line_id))
        .map((r) => ({ ...r, cells: columns.value.map((col) => cellOf(r, col))})),
    );
    const grid = computed(() => ({
      "--cols": `${LINE_COL}px repeat(${columns.value.length}, minmax(${STAGE_COL}px, 1fr))`,
      minWidth: `${LINE_COL + columns.value.length * STAGE_COL}px`,
    }));
    return { data, error, picked, expanded, openRows, rows, columns, grid, toggle, load, LINES };
  },
  template: `
    <section class="lstage" :aria-label="LINES.stages.aria">
      <ErrorNotice v-if="error" :text="error" @retry="load" />
      <p v-else-if="!data" class="page__hint">{{ LINES.stages.loading }}</p>
      <template v-else>
        <p class="lstage__hint">{{ LINES.stages.hint }}</p>
        <p v-if="!openRows.length" class="lines__none">{{ LINES.stages.none }}</p>
        <div v-else class="lstage__pick" role="group" :aria-label="LINES.stages.pickAria">
          <button v-for="r in openRows" :key="r.line_id" type="button" class="lstage__chip" :class="{ 'lstage__chip--on': picked.has(r.line_id) }" :style="r.vars" :aria-pressed="picked.has(r.line_id)" :title="r.name" @click="toggle(r.line_id)">
            <span class="lstage__dot" aria-hidden="true"></span><span class="lstage__chip-name">{{ r.name }}</span>
          </button>
        </div>
        <p v-if="openRows.length && !rows.length" class="lines__none">{{ LINES.stages.noPick }}</p>
        <div v-if="rows.length && columns.length" class="lstage__frame">
          <div class="lstage__grid" role="table" :style="grid">
            <div class="lstage__row lstage__row--head" role="row">
              <div class="lstage__corner" role="columnheader">{{ LINES.stages.lineCol }}</div>
              <div v-for="c in columns" :key="c.key" class="lstage__colhead" role="columnheader">
                <span class="lstage__colname" :title="c.label">{{ c.label }}</span>
                <span v-if="c.sub" class="lstage__colsub">{{ c.sub }}</span>
                <button v-if="c.fold" type="button" class="lstage__fold" :aria-expanded="expanded" @click="expanded = true">{{ LINES.stages.expand }}</button>
                <button v-else-if="c.first" type="button" class="lstage__fold" :aria-expanded="expanded" @click="expanded = false">{{ LINES.stages.collapse }}</button>
              </div>
            </div>
            <div v-for="r in rows" :key="r.line_id" class="lstage__row" :style="r.vars" role="row">
              <div class="lstage__linehead" role="rowheader"><span class="lstage__linename" :title="r.name">{{ r.name }}</span><LineTags :line="r" /></div>
              <div v-for="(cell, i) in r.cells" :key="columns[i].key" class="lstage__cell" role="cell">
                <span v-for="rec in cell.records" :key="rec.record_id" class="lstage__rec" :title="rec.text">{{ rec.text }}</span>
                <span v-if="cell.more" class="lstage__more">{{ LINES.stages.more(cell.more) }}</span>
                <span v-for="n in cell.notes" :key="n" class="lstage__note">{{ n }}</span>
              </div>
            </div>
          </div>
        </div>
      </template>
    </section>`,
};
