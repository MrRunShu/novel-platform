import { computed, onBeforeUnmount, ref, watch } from "vue";
import { latestOnly } from "../latest.js";
import { ConfirmDialog, dropDrafts, EditInPlace, Glyph, SearchBox, StateBlock, reasonOf, useDismiss } from "../ui/index.js";
import { COMMON, REMOVE } from "../labels/base.js";
import { SESSIONS, snippet, sessionSub } from "./labels.js";

const SEARCH_WAIT = 250; // 停手这么久才搜
const NAME_MAX = 40;

const BIN = "M3 4.5h10M6.2 4.5V3h3.6v1.5M4.3 4.5l.6 8.5h6.2l.6-8.5";

// 顶上的当前对话名，点开是全书的对话：切换、新对话、搜说过的话、改名、删除（都在那一行里做）。
export default {
  components: { ConfirmDialog, EditInPlace, Glyph, SearchBox, StateBlock },
  props: {
    sessions: { type: Array, default: null }, // [{id, title, last_used, started_on}]；null = 还没读出来
    currentId: { type: String, default: "" }, // 空 = 新对话，说了第一句才会有
    actions: { type: Object, required: true }, // {searchSessions(词), renameSession(id, 名字), removeSession(id)}，都返回 Promise
  },
  emits: ["open", "add"], // open {id, row}：row 是搜到的那句话的 id，直接切换时没有
  setup(props, { emit }) {
    const root = ref(null);
    const open = ref(false);
    const removing = ref(null); // 要删的那个对话
    const error = ref("");
    const query = ref("");
    const hits = ref(null); // 搜到的；null = 还没搜出来
    // 正在改名时 Esc 归输入框；确认删除的框开着时，点它不算点外面
    useDismiss(root, () => open.value && !removing.value && !root.value.querySelector(".ui-edit"), () => (open.value = false));

    const nameOf = (s) => s?.title || SESSIONS.untitled;
    const byId = (id) => props.sessions?.find((s) => s.id === id);
    const current = computed(() => nameOf(byId(props.currentId)));
    const searching = computed(() => !!query.value.trim());
    const rows = computed(() => {
      if (!searching.value) return (props.sessions || []).map((s) => ({ key: s.id, id: s.id, row: "", name: nameOf(s), sub: sessionSub(s) }));
      const word = query.value.trim();
      return (hits.value || []).map((h) => ({
        key: h.session_id + h.uuid, id: h.session_id, row: h.uuid, name: h.title || SESSIONS.untitled, hit: true,
        sub: `${h.role === "user" ? SESSIONS.me : SESSIONS.ai}：${snippet(h.text, word)}`,
      }));
    });

    const begin = latestOnly();
    let timer = null;
    watch(query, (now) => {
      const isLatest = begin();
      clearTimeout(timer);
      hits.value = null;
      error.value = "";
      const word = now.trim();
      if (!word) return;
      timer = setTimeout(async () => {
        try {
          const found = await props.actions.searchSessions(word);
          if (isLatest()) hits.value = found;
        } catch (e) {
          if (isLatest()) error.value = reasonOf(e);
        }
      }, SEARCH_WAIT);
    });
    onBeforeUnmount(() => clearTimeout(timer));

    function toggle() {
      open.value = !open.value;
      query.value = error.value = "";
    }
    function go(r) {
      open.value = false;
      if (r.row || r.id !== props.currentId) emit("open", { id: r.id, row: r.row });
    }
    function add() {
      open.value = false;
      emit("add");
    }
    const dropWords = () => (dropDrafts(`chat:${removing.value.id}`), (removing.value = null)); // 打到一半的话跟着对话一起不要了
    const rename = (id) => (title) => {
      if (!title) return Promise.resolve(); // 清空等于没改
      return props.actions.renameSession(id, title);
    };
    return { root, open, removing, error, query, hits, current, searching, rows, toggle, go, add, rename, dropWords, byId, NAME_MAX, BIN, COMMON, REMOVE, SESSIONS };
  },
  template: `
    <div ref="root" class="ch-ses">
      <button type="button" class="ch-ses__now" :class="{ 'ch-ses__now--on': open }" :title="SESSIONS.switch" :aria-expanded="open" @click="toggle"><span class="ui-one">{{ current }}</span><Glyph name="down" /></button>
      <div v-if="open" class="ch-ses__pop" role="dialog" :aria-label="SESSIONS.all">
        <div class="ch-ses__top"><button type="button" class="ch-ses__add" @click="add">{{ SESSIONS.add }}</button>
          <SearchBox v-model="query" class="ch-ses__q" :label="SESSIONS.search" small /></div>
        <div v-if="error" class="ch-fail ch-ses__err" role="alert">{{ error }}</div>
        <div class="ch-ses__list" data-scroll>
          <div v-for="r in rows" :key="r.key" class="ch-ses__row" :class="{ 'ch-ses__row--on': r.id === currentId && !r.hit }">
            <EditInPlace class="ch-ses__edit" :keep="'session:' + r.key + '/name'" :value="byId(r.id)?.title || ''" :label="SESSIONS.name" :placeholder="SESSIONS.untitled" :save="rename(r.id)" :max="NAME_MAX" buttons><template #view="{ edit }">
              <button type="button" class="ch-ses__go" @click="go(r)"><b class="ui-one" :title="r.name">{{ r.name }}</b><small class="ui-one">{{ r.sub }}</small></button>
              <span v-if="!r.hit" class="ch-ses__tools">
                <button type="button" :title="COMMON.rename" :aria-label="COMMON.rename" @click="edit"><Glyph name="edit" :size="15" /></button>
                <button type="button" :title="COMMON.remove" :aria-label="COMMON.remove" @click="removing = r">
                  <svg width="15" height="15" viewBox="0 0 16 16" aria-hidden="true"><path :d="BIN" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round" /></svg></button></span>
            </template></EditInPlace>
          </div>
          <StateBlock v-if="!sessions" kind="loading" inline />
          <StateBlock v-else-if="searching && !hits && !error" kind="loading" inline />
          <div v-else-if="!rows.length && !error" class="ch-ses__none">{{ searching ? COMMON.noMatch : SESSIONS.none }}</div>
        </div>
      </div>
      <ConfirmDialog v-if="removing" :title="SESSIONS.removeTitle(removing.name)" :gone="SESSIONS.removeGone" :kept="SESSIONS.removeKept" :note="REMOVE.final" :action="COMMON.remove"
                     :work="() => actions.removeSession(removing.id)" @done="dropWords" @cancel="removing = null" />
    </div>`,
};
