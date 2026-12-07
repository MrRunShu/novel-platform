import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { errorText } from "../api.js";
import { CHAT_SESSIONS as L } from "../labels.js";
import { chatSessions, createSession, removeSession, renameSession, selectSession, sessionOf } from "../stores/chatSessions.js";
import Icon from "./Icon.js";

// 聊天顶上的"当前对话名 ▾"和弹出的对话列表（盖在聊天上）：切换、新建对话/推演、改名、删除。
// 改名和删除确认都在行内：整行点击是切换，所以改名只靠悬停才出现的铅笔，删除确认不用原生弹窗。
const SEARCH_FROM = 9; // 对话超过 8 个才出现搜索框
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

export default {
  components: { Icon },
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
    const searchable = computed(() => chatSessions.list.length >= SEARCH_FROM);
    const rows = computed(() => {
      const q = query.value.trim();
      return chatSessions.list
        .filter((s) => !q || displayName(s).includes(q))
        .map((s) => ({ ...s, name: displayName(s), when: whenText(s) }));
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
    return { L, open, label, current, searchable, rows, query, editingId, confirmId, draft, error, root, button, toggle, pick, make, edit, save, ask, really, reset, chatSessions };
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
        <input v-if="searchable" v-model="query" class="ses__search" type="search" :aria-label="L.search" :placeholder="L.search">
        <p v-if="error" class="form-error ses__error" role="alert">{{ error }}</p>
        <div class="ses__list">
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
          <p v-if="searchable && query && !rows.length" class="ses__hint">{{ L.searchNone }}</p>
        </div>
      </div>
    </div>`,
};
