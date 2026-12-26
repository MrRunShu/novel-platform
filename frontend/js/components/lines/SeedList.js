import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import ErrorNotice from "../ErrorNotice.js";
import { api, errorText } from "../../api.js";
import { LINES } from "../../labels.js";
import { linesPath } from "../../nodes.js";

// 线库页的"伏笔"看法：全书的伏笔一行一笔（seeds 表的行，线上记录埋下的也在其中），只读。
// 一行写：埋了什么、埋在哪、打算在哪收、挂哪条线（可以不挂）、收了没；挂了线的行有"去线里看"。顶上按卷、按收没收筛选，筛选条下面一行写"共 N 笔"。
// 不显示参照线上的伏笔和待确认的记录（后端已排除）。
export default {
  components: { ErrorNotice },
  props: {
    novelId: { type: String, required: true },
    tick: { type: Number, default: 0 }, // 页面里别处改了数据就加一，这里重取
  },
  setup(props) {
    const router = useRouter();
    const items = ref(null);
    const error = ref("");
    const volume = ref(-1); // -1 全部；否则是卷号（0 是还没排到卷的）
    const state = ref("all"); // all | open | closed
    let loadId = 0;

    async function load() {
      const mine = ++loadId;
      error.value = "";
      try {
        const got = await api("GET", `/novels/${encodeURIComponent(props.novelId)}/seeds`);
        if (mine === loadId) items.value = got;
      } catch (e) {
        if (mine === loadId) error.value = errorText(e);
      }
    }
    watch(() => [props.novelId, props.tick], load, { immediate: true });
    watch(
      () => props.novelId,
      () => (items.value = null),
    );

    const S = LINES.seeds;
    // 筛选用的卷：按伏笔出现的先后，各卷一项（卷 id 或 null：不在卷内）
    const volumes = computed(() => [...new Map((items.value ?? []).map((s) => [s.volume_id, s.volume_name])).entries()].map(([id, name]) => ({ id, name })));
    const chipLabel = (v) => (v.id ? v.name || LINES.unnamedVolume : S.noVolume);
    const shown = computed(() =>
      (items.value ?? [])
        .filter((s) => (volume.value === -1 || s.volume_id === volume.value) && (state.value === "all" || (state.value === "closed") === (s.status === "closed")))
        .map((s) => ({
          ...s,
          at: s.chapter_label || S.undecided,
          closeAt: [s.close_label, s.plan_close].filter(Boolean).join(" · ") || S.undecided,
          statusText: s.status === "closed" ? S.closed : s.status === "planned" ? S.planned : S.open,
        })),
    );
    const goLine = (s) => router.push(linesPath(props.novelId, s.line_id));
    const states = [
      { key: "all", label: S.all },
      { key: "open", label: S.open },
      { key: "closed", label: S.closed },
    ];
    return { items, error, volume, state, volumes, chipLabel, shown, states, goLine, load, S, LINES };
  },
  template: `
    <section class="lseed" :aria-label="S.aria">
      <ErrorNotice v-if="error" :text="error" @retry="load" />
      <p v-else-if="!items" class="page__hint">{{ LINES.loading }}</p>
      <template v-else>
        <p class="seedlist__hint">{{ S.hint }}</p>
        <div class="lseed__filters">
          <div class="lseed__group" role="group" :aria-label="S.volume">
            <span class="lseed__k">{{ S.volume }}</span>
            <button type="button" class="lseed__chip" :class="{ 'lseed__chip--on': volume === -1 }" :aria-pressed="volume === -1" @click="volume = -1">{{ S.all }}</button>
            <button v-for="v in volumes" :key="v.id ?? 'none'" type="button" class="lseed__chip" :class="{ 'lseed__chip--on': volume === v.id }" :aria-pressed="volume === v.id" @click="volume = v.id">{{ chipLabel(v) }}</button>
          </div>
          <div class="lseed__group" role="group" :aria-label="S.status">
            <span class="lseed__k">{{ S.status }}</span>
            <button v-for="o in states" :key="o.key" type="button" class="lseed__chip" :class="{ 'lseed__chip--on': state === o.key }" :aria-pressed="state === o.key" @click="state = o.key">{{ o.label }}</button>
          </div>
        </div>
        <span class="lseed__total">{{ S.total(shown.length) }}</span>
        <div v-if="shown.length" class="lseed__frame">
          <div class="lseed__table" role="table">
            <div class="lseed__row lseed__row--head" role="row">
              <span role="columnheader">{{ S.cols.what }}</span><span role="columnheader">{{ S.cols.at }}</span><span role="columnheader">{{ S.cols.closeAt }}</span><span role="columnheader">{{ S.cols.line }}</span><span role="columnheader">{{ S.cols.state }}</span>
            </div>
            <div v-for="s in shown" :key="s.id" class="lseed__row" role="row">
              <span class="lseed__what" role="cell" :title="s.what">{{ s.what }}</span>
              <span class="lseed__cell" role="cell" :title="s.at">{{ s.at }}</span>
              <span class="lseed__cell" role="cell" :title="s.closeAt">{{ s.closeAt }}</span>
              <span class="lseed__cell lseed__line" role="cell">
                <template v-if="s.line_id"><span class="lseed__line-name" :title="s.line_name">{{ s.line_name }}</span><button type="button" class="lkb" :aria-label="S.goLineAria(s.what)" @click="goLine(s)">{{ S.goLine }}</button></template>
                <span v-else class="lseed__noline">{{ S.noLine }}</span>
              </span>
              <span role="cell"><span class="lseed__state" :class="'lseed__state--' + s.status">{{ s.statusText }}</span></span>
            </div>
          </div>
        </div>
        <p v-else class="lines__none">{{ items.length ? S.none : S.empty }}</p>
      </template>
    </section>`,
};
