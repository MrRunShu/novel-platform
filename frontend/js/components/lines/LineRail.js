import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import Icon from "../Icon.js";
import LineBars from "./LineBars.js";
import LineTags from "./LineTags.js";
import LineTrack from "./LineTrack.js";
import { api, errorText } from "../../api.js";
import { LINES } from "../../labels.js";
import { lineVars } from "../../lines/lineColors.js";
import { linesPath } from "../../nodes.js";
import { chat } from "../../stores/chat.js";

// 左栏里的线库（整卷页和故事卡页共用）：占原来目录那一栏的位置，宽度跟着目录栏（页面框架给的 240），由页面的目录组件决定什么时候换成它。
// 两页都是每条线一个"加入"，再点一次取下；只在这张表上不同：整卷页写进卷的 line_ids，故事卡页写进卡的 attached_lines，
// 都是线 id 的列表，经各自的 console 接口保存。
const MODES = {
  volume: { field: "line_ids", empty: LINES.noOpenMatch, back: LINES.backToVolume, jump: true, aria: LINES.joinAria },
  card: { field: "attached_lines", empty: LINES.noMatch, back: LINES.backToCard, jump: false, aria: LINES.joinCardAria },
};

export default {
  components: { Icon, LineBars, LineTags, LineTrack },
  props: {
    novelId: { type: String, required: true },
    mode: { type: String, required: true }, // volume | card
    selected: { type: Array, default: () => [] }, // 已选的线 id
    endpoint: { type: String, required: true }, // 这一卷（这张卡）的 console 接口路径
  },
  emits: ["close", "saved"],
  setup(props, { emit }) {
    const router = useRouter();
    const cfg = MODES[props.mode];
    const all = ref([]);
    const q = ref("");
    const error = ref("");
    const picked = ref(new Set());
    const sync = () => (picked.value = new Set(props.selected));
    watch(() => props.selected, sync, { immediate: true });

    async function load() {
      try {
        all.value = await api("GET", `/novels/${encodeURIComponent(props.novelId)}/lines`);
      } catch (e) {
        error.value = errorText(e);
      }
    }
    onMounted(load);
    watch(() => chat.suggestTick, load); // 别处（聊天、控制台、章页）采纳了新线，它就该出现在这里

    const rows = computed(() => {
      const kw = q.value.trim();
      return all.value
        .filter((l) => l.state === "" && (l.open || picked.value.has(l.id)))
        .filter((l) => !kw || l.name.includes(kw) || l.people.some((p) => p.name.includes(kw)))
        .map((l) => ({ ...l, vars: lineVars(l.serial), on: picked.value.has(l.id) }));
    });

    async function save(next) {
      const before = picked.value;
      picked.value = next;
      error.value = "";
      try {
        await api("PUT", props.endpoint, { [cfg.field]: [...next] });
        emit("saved");
      } catch (e) {
        picked.value = before;
        error.value = errorText(e);
      }
    }
    function toggle(line) {
      const next = new Set(picked.value);
      if (next.has(line.id)) next.delete(line.id);
      else next.add(line.id);
      return save(next);
    }
    const jump = (line) => cfg.jump && router.push(linesPath(props.novelId, line.id));

    return { cfg, q, rows, error, toggle, jump, LINES };
  },
  template: `
    <nav class="lib" :aria-label="LINES.library">
      <div class="toc__top">
        <span class="toc__title"><LineBars /><span class="toc__name">{{ LINES.library }}</span></span>
        <span class="toc__arrows"><button type="button" class="toc__arrow lib__close" :aria-label="cfg.back" @click="$emit('close')"><Icon name="back" :size="20" :stroke="2.2" /></button></span>
      </div>
      <label class="lib__search">
        <Icon name="search" :size="16" /><input v-model="q" type="text" :placeholder="LINES.searchShort" :aria-label="LINES.search">
      </label>
      <p v-if="error" class="form-error lib__error" role="alert">{{ error }}</p>
      <div class="lib__list">
        <div v-for="l in rows" :key="l.id" class="lib__row" :class="{ 'lib__row--on': l.on && mode === 'card' }" :style="l.vars" @dblclick="jump(l)">
          <div class="lib__head">
            <span class="lib__tag" aria-hidden="true"></span>
            <span class="lib__text"><span class="lib__namerow"><span class="lib__name" :title="l.name">{{ l.name }}</span><LineTags :line="l" /></span><span class="lib__role">{{ l.role }}</span></span>
            <button type="button" class="lib__add" :class="{ 'lib__add--on': l.on }" :aria-pressed="l.on" :aria-label="cfg.aria(l.name, l.on)" @click="toggle(l)" @dblclick.stop>{{ l.on ? LINES.joined : LINES.join }}</button>
          </div>
          <LineTrack class="lib__track" :nodes="l.recent_nodes" :closed="!l.open" />

        </div>
        <p v-if="!rows.length" class="lib__empty">{{ q.trim() ? cfg.empty(q.trim()) : LINES.none }}</p>
      </div>
    </nav>`,
};
