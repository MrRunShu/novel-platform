import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { errorText } from "../api.js";
import { CHAT_SESSIONS as L, REQUESTS } from "../labels.js";
import { latestOnly } from "../latest.js";
import { chat } from "../stores/chat.js";
import { chatSessions, createSession, removeSession, renameSession, searchSessions, selectSession, sessionOf } from "../stores/chatSessions.js";
import Icon from "./Icon.js";
import RequestView from "./RequestView.js";

// 聊天顶上的"当前对话名 ▾"和弹出的对话列表（盖在聊天上）：切换、新建对话/推演、改名、删除。
// 改名和删除确认都在行内：整行点击是切换，所以改名只靠悬停才出现的铅笔，删除确认不用原生弹窗。
const SEARCH_WAIT = 250; // 停手这么久才搜
const AROUND = 20; // 搜索结果里命中处前后各带几个字
const NEW_MINUTES = 10;

export const displayName = (s) => s.title || (s.deduce ? L.untitledDeduce : L.untitled);

// "刚刚 · 在整卷页"、"昨天 · …"、"12-03 · 在世界观页"：时间用本地时区；started_on 是 world / volume:<卷id> / card:<卡id>
export function whenText(session, now = new Date()) {
  const at = new Date(session.last_used);
  const day = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
  const days = Math.round((day(now) - day(at)) / 86400000);
  const pad = (n) => String(n).padStart(2, "0");
  const when =
    now - at < NEW_MINUTES * 60000 ? L.just : days <= 0 ? L.today : days === 1 ? L.yesterday : `${pad(at.getMonth() + 1)}-${pad(at.getDate())}`;
  return L.at(when, L.pages[session.started_on.split(":")[0]] ?? L.pages.world);
}

// 一句话里命中处的前后文
function snippetOf(text, query) {
  const at = text.toLowerCase().indexOf(query.toLowerCase());
  const from = Math.max(0, at - AROUND);
  const to = from + query.length + AROUND * 2;
  return `${from ? "…" : ""}${text.slice(from, to)}${to < text.length ? "…" : ""}`;
}

export default {
  components: { Icon, RequestView },
  props: {
    novelId: { type: String, required: true },
    scope: { type: String, required: true }, // 此刻的页面范围：新建对话时记成"在哪个页面开始的"
  },
  setup(props) {
    const open = ref(false);
    const editingId = ref("");
    const confirmId = ref("");
    const draft = ref("");
    const query = ref("");
    const error = ref("");
    const root = ref(null);

    const current = computed(() => sessionOf(chatSessions.currentId));
    const label = computed(() => (current.value ? displayName(current.value) : L.untitled));
    const rows = computed(() => chatSessions.list.map((s) => ({ ...s, name: displayName(s), when: whenText(s) })));
    // 搜的是这本书所有对话里说过的话；null 是还没搜出来
    const hits = ref(null);
    const showJobs = ref(false);
    const beginSearch = latestOnly();
    let waitSearch = null;
    watch(query, (now) => {
      const q = now.trim();
      const isLatest = beginSearch();
      clearTimeout(waitSearch);
      hits.value = null;
      error.value = "";
      if (!q) return;
      waitSearch = setTimeout(async () => {
        try {
          const found = await searchSessions(props.novelId, q);
          if (!isLatest()) return;
          hits.value = found.map((h) => {
            const session = sessionOf(h.session_id);
            const name = session ? displayName(session) : h.title || L.untitled;
            return { ...h, name, who: h.role === "user" ? REQUESTS.me : REQUESTS.ai, shown: snippetOf(h.text, q) };
          });
        } catch (e) {
          if (isLatest()) error.value = errorText(e);
        }
      }, SEARCH_WAIT);
    });

    const reset = () => {
      editingId.value = confirmId.value = error.value = query.value = "";
    };
    const toggle = () => {
      open.value = !open.value;
      reset();
    };
    const button = ref(null);
    const close = (refocus = true) => {
      open.value = false;
      reset();
      if (refocus) button.value?.focus(); // 菜单关了，焦点回到触发它的按钮
    };
    const onOutside = (e) => root.value && !root.value.contains(e.target) && close(false); // 点到别处：焦点跟着点击走，不抢回
    const onKey = (e) => e.key === "Escape" && open.value && close();
    watch(open, (now) => {
      const act = now ? "addEventListener" : "removeEventListener";
      document[act]("mousedown", onOutside);
      document[act]("keydown", onKey);
    });
    onBeforeUnmount(() => {
      document.removeEventListener("mousedown", onOutside);
      document.removeEventListener("keydown", onKey);
    });

    // 失败（比如没连上）时留着菜单并说原因
    async function attempt(action) {
      error.value = "";
      try {
        await action();
        return true;
      } catch (e) {
        error.value = errorText(e);
        return false;
      }
    }
    const pick = (s) => {
      selectSession(s.id);
      close();
    };
    const go = (hit) => {
      chat.jump = { sessionId: hit.session_id, uuid: hit.uuid };
      pick({ id: hit.session_id });
    };
    const jobs = () => {
      close(false);
      showJobs.value = true;
    };
    let making = false; // 请求还没回来时再点不算：否则连点会建出两个
    const make = async (deduce) => {
      if (making) return;
      making = true;
      if (await attempt(() => createSession(props.novelId, { deduce, startedOn: props.scope }))) close();
      making = false;
    };
    async function edit(s) {
      reset();
      editingId.value = s.id;
      draft.value = s.name;
      await nextTick();
      const field = root.value?.querySelector(".ses__input");
      field?.focus();
      field?.select();
    }
    async function save(s) {
      const name = draft.value.trim();
      if (!name) return void (error.value = "名字不能是空的");
      if (name === s.name || (await attempt(() => renameSession(props.novelId, s.id, name)))) editingId.value = "";
    }
    const ask = (s) => {
      reset();
      confirmId.value = s.id;
    };
    const really = async (s) => {
      if (await attempt(() => removeSession(props.novelId, s.id))) confirmId.value = "";
    };
    return { L, R: REQUESTS, hits, go, jobs, showJobs, open, label, current, rows, query, editingId, confirmId, draft, error, root, button, toggle, pick, make, edit, save, ask, really, reset, chatSessions };
  },
  template: `
    <div ref="root" class="ses">
      <button ref="button" type="button" class="ses__btn" aria-haspopup="true" :aria-expanded="open" :title="L.buttonTitle(label)" @click="toggle">
        <span class="ses__name">{{ label }}</span>
        <span v-if="current?.deduce" class="ses__tag">{{ L.deduceTag }}</span>
        <Icon name="down" :size="16" :stroke="2.2" />
      </button>
      <div v-if="open" class="ses__menu" role="group" :aria-label="L.menu">
        <div class="ses__new">
          <button type="button" class="ses__new-chat" @click="make(false)">{{ L.newChat }}</button>
          <button type="button" class="ses__new-deduce" @click="make(true)">{{ L.newDeduce }}</button>
        </div>
        <span class="ses__hint">{{ L.hint }}</span>
        <input v-model="query" class="ses__search" type="search" :aria-label="L.search" :placeholder="L.search">
        <p v-if="error" class="form-error ses__error" role="alert">{{ error }}</p>
        <div v-if="query.trim()" class="ses__list">
          <button v-for="h in hits" :key="h.session_id + h.uuid" type="button" class="ses__hit" @click="go(h)">
            <span class="ses__when">{{ h.name }} · {{ h.who }}</span><span class="ses__found">{{ h.shown }}</span>
          </button>
          <p v-if="hits && !hits.length" class="ses__hint">{{ L.searchNone }}</p>
        </div>
        <div v-else class="ses__list">
          <div v-for="r in rows" :key="r.id" class="ses__row" :class="{ 'ses__row--on': r.id === chatSessions.currentId }">
            <template v-if="editingId === r.id">
              <span class="ses__edit">
                <input v-model="draft" class="ses__input" type="text" maxlength="40" :aria-label="L.renameInput" @keydown.enter.prevent="save(r)" @keydown.esc.stop="editingId = ''">
                <button type="button" class="ses__ok" @click="save(r)">{{ L.save }}</button>
                <button type="button" class="ses__no" @click="editingId = ''">{{ L.cancel }}</button>
              </span>
            </template>
            <template v-else>
              <button type="button" class="ses__pick" :title="r.name" @click="pick(r)">
                <span class="ses__line"><span class="ses__title">{{ r.name }}</span><span v-if="r.deduce" class="ses__tag ses__tag--small">{{ L.deduceTag }}</span></span>
                <span class="ses__when">{{ r.when }}</span>
              </button>
              <span class="ses__ops">
                <button type="button" class="ses__pen" :aria-label="L.rename" :title="L.rename" @click="edit(r)"><Icon name="pencil" :size="15" /></button>
                <button type="button" class="ses__del" :aria-label="L.removeAria" :title="L.remove" @click="ask(r)">{{ L.remove }}</button>
              </span>
            </template>
            <span v-if="confirmId === r.id" class="ses__confirm">{{ L.removeConfirm }}
              <button type="button" class="ses__sure" @click="really(r)">{{ L.remove }}</button>
              <button type="button" class="ses__no" @click="confirmId = ''">{{ L.cancel }}</button>
            </span>
          </div>
        </div>
        <button type="button" class="ses__jobs" @click="jobs">{{ R.allJobs }}</button>
      </div>
      <RequestView v-if="showJobs" :novel-id="novelId" @close="showJobs = false" />
    </div>`,
};
