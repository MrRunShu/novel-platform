import { computed, onMounted, ref } from "vue";
import { api, errorText } from "../api.js";
import { formatNumber, relativeTime } from "../format.js";
import { REQUESTS as L } from "../labels.js";
import { chatSessions } from "../stores/chatSessions.js";
import ErrorNotice from "./ErrorNotice.js";

const asJson = (value) => (typeof value === "string" ? value : JSON.stringify(value, null, 2));
// 消息内容是一串字，或一串块（文字、思考、别的）
const blockText = (b) => {
  if (typeof b === "string") return b;
  if (b.type === "text") return b.text;
  return b.type === "thinking" ? `【${L.thinking}】${b.thinking}` : asJson(b);
};
const textOf = (content) => (Array.isArray(content) ? content.map(blockText).join("\n") : String(content ?? ""));
const callsText = (calls) => (calls ?? []).map((c) => `${c.name}\n${asJson(c.args)}`).join("\n\n");

const usageText = (usage) =>
  Object.entries(L.usage)
    .filter(([key]) => usage[key])
    .map(([key, name]) => `${name} ${formatNumber(usage[key])}`)
    .join(" · ");

// 一行调用的两行字：干什么的；什么时候、哪个对话、什么型号、用量
function rowOf(entry) {
  const session = chatSessions.list.find((s) => s.id === entry.session);
  return {
    ...entry,
    name: [entry.job || L.reply, entry.block !== entry.job && entry.block, entry.error && L.failed].filter(Boolean).join(" · "),
    meta: [relativeTime(entry.time), session?.title, entry.model, usageText(entry.usage)].filter(Boolean).join(" · "),
  };
}

// AI 每次发给模型什么、拿回什么。session / chapter 限定清单范围（都不给是整本书）；
// requestId 是要直接打开的那次调用（聊天里某条回复），认不到时按 turn（作者那一句）找。
export default {
  components: { ErrorNotice },
  props: {
    novelId: { type: String, required: true },
    session: { type: String, default: "" },
    chapter: { type: String, default: "" },
    requestId: { type: String, default: "" },
    turn: { type: String, default: "" },
  },
  emits: ["close"],
  setup(props) {
    const dialog = ref(null);
    const body = ref(null);
    const rows = ref(null); // null 是还在读
    const shown = ref(null); // 打开的那一次的详情
    const note = ref("");
    const error = ref("");
    const base = `/novels/${encodeURIComponent(props.novelId)}/requests`;

    async function open(id) {
      error.value = "";
      try {
        shown.value = await api("GET", `${base}/${encodeURIComponent(id)}`);
        if (body.value) body.value.scrollTop = 0;
      } catch (e) {
        error.value = errorText(e);
      }
    }
    async function load() {
      const params = new URLSearchParams(Object.entries({ session: props.session, chapter: props.chapter }).filter(([, v]) => v));
      try {
        const all = (await api("GET", `${base}?${params}`)).reverse(); // 新的在前
        let list = all;
        if (props.requestId) {
          const own = all.filter((r) => r.id === props.requestId);
          const sameTurn = own.length ? own : all.filter((r) => r.turn === props.turn);
          if (sameTurn.length) list = sameTurn;
          else if (all.length) note.value = L.noOwn;
        }
        rows.value = list.map(rowOf);
        if (props.requestId && list.length === 1) await open(list[0].id);
      } catch (e) {
        error.value = errorText(e);
        rows.value = [];
      }
    }
    onMounted(() => {
      dialog.value.showModal();
      load();
    });

    const detail = computed(() => {
      const d = shown.value;
      if (!d) return null;
      return {
        ...rowOf(d),
        messages: d.messages.map((m) => ({
          title: [L.types[m.type] ?? m.type, m.name].filter(Boolean).join(" · "),
          text: [textOf(m.content), callsText(m.tool_calls)].filter(Boolean).join("\n\n") || L.empty,
        })),
        system: d.system || L.empty,
        tools: d.tools
          .map((t) => t.function ?? t)
          .map((t) => ({ name: t.name, text: `${t.description ?? ""}\n\n${L.params}\n${asJson(t.parameters ?? {})}` })),
        reply: d.reply,
        calls: callsText(d.reply.tool_calls),
        results: d.tool_results.map((r) => ({ tool: r.tool, text: r.error || r.result || L.empty })),
      };
    });
    const onBackdrop = (e, emit) => e.target === dialog.value && emit("close");
    return { L, dialog, body, rows, shown, detail, note, error, open, onBackdrop };
  },
  template: `
    <dialog ref="dialog" class="dialog req" :aria-label="L.title" @cancel.prevent="$emit('close')" @click="onBackdrop($event, $emit)">
      <div class="req__frame">
        <header class="req__head">
          <button v-if="detail" type="button" class="soft-btn" @click="shown = null">{{ L.back }}</button>
          <h2>{{ L.title }}</h2>
          <button type="button" class="soft-btn" autofocus @click="$emit('close')">{{ L.close }}</button>
        </header>
        <div ref="body" class="req__body">
          <ErrorNotice v-if="error" :text="error" />
          <template v-if="detail">
            <div><div class="req__name">{{ detail.name }}</div><div class="req__meta">{{ detail.meta }}</div></div>
            <ErrorNotice v-if="detail.error" :text="detail.error" />
            <h3 class="req__h">{{ L.system }}</h3>
            <pre class="req__text">{{ detail.system }}</pre>
            <h3 class="req__h">{{ L.messages(detail.messages.length) }}</h3>
            <details v-for="(m, i) in detail.messages" :key="i" class="req__block" open><summary>{{ m.title }}</summary><pre class="req__text">{{ m.text }}</pre></details>
            <h3 class="req__h">{{ detail.tools.length ? L.tools(detail.tools.length) : L.noTools }}</h3>
            <details v-for="t in detail.tools" :key="t.name" class="req__block"><summary>{{ t.name }}</summary><pre class="req__text">{{ t.text }}</pre></details>
            <h3 class="req__h">{{ L.answer }}</h3>
            <details v-if="detail.reply.thinking" class="req__block"><summary>{{ L.thinking }}</summary><pre class="req__text">{{ detail.reply.thinking }}</pre></details>
            <pre class="req__text">{{ detail.reply.text || L.empty }}</pre>
            <details v-if="detail.calls" class="req__block" open><summary>{{ L.calls }}</summary><pre class="req__text">{{ detail.calls }}</pre></details>
            <template v-if="detail.results.length">
              <h3 class="req__h">{{ L.results }}</h3>
              <details v-for="(r, i) in detail.results" :key="i" class="req__block" open><summary>{{ r.tool }}</summary><pre class="req__text">{{ r.text }}</pre></details>
            </template>
          </template>
          <template v-else>
            <p v-if="!rows" class="req__meta">{{ L.loading }}</p>
            <p v-else-if="!rows.length && !error" class="req__meta">{{ L.none }}</p>
            <p v-if="note" class="req__meta">{{ note }}</p>
            <button v-for="r in rows" :key="r.id" type="button" class="req__row" @click="open(r.id)"><span class="req__name">{{ r.name }}</span><span class="req__meta">{{ r.meta }}</span></button>
          </template>
        </div>
      </div>
    </dialog>`,
};
