import { computed, ref } from "vue";
import { errorText } from "../api.js";
import { CHAPTER_STATUS } from "../chapterInfo.js";
import { formatNumber, wordCount } from "../format.js";
import { LABELS } from "../labels.js";
import { STATUS } from "../status.js";

// 聚焦页脚（画布 pl-foot），按卡的状态出现一种：
//   还没被认可（pending 为 new / replan）：采纳这张卡 / 拒绝 / 写第 N 章；
//   AI 建的卡已采纳、一章还没写：已采纳，写第 N 章；
//   所有章都写完：标记为已完成，点了变成文字；"已完成"只是个标记，不锁。
// 采纳、拒绝和聊天里的建议卡是同一套（suggestionActions），由上层传进来；"写第 N 章"就是认可并开始写（后端写章时认可），交给上层。
const F = LABELS.foot;

export default {
  props: {
    card: { type: Object, required: true }, // GET 卡：id、title、status、source、pending、story、preview、endpoint
    chapters: { type: Array, required: true },
    next: { type: Object, default: null }, // 下一个要写的待写章
    busy: Boolean, // 正在写章
    actions: { type: Object, required: true }, // suggestionActions 的 {accept, reject}
    markDone: { type: Function, required: true }, // () => Promise：把卡标记为已完成
  },
  emits: ["write"],
  setup(props) {
    const error = ref("");
    const working = ref(false);
    const planning = ref(false); // 采纳一张还没有章的点子卡：此时才规划，要等一会
    async function run(action) {
      working.value = true;
      error.value = "";
      try {
        await action();
      } catch (e) {
        error.value = errorText(e);
      } finally {
        working.value = false;
      }
    }
    // 聊天里的建议卡一项该有的样子
    const item = () => ({
      card_id: props.card.id,
      title: props.card.title,
      one_line: props.card.story || props.card.preview,
      chapters: props.chapters.map((c) => c.task),
      endpoint: props.card.endpoint,
      state: props.card.pending,
    });

    const pending = computed(() => ["new", "replan"].includes(props.card.pending));
    const writtenAny = computed(() => props.chapters.some((c) => c.status !== CHAPTER_STATUS.PLANNED));
    const allDone = computed(() => props.chapters.length > 0 && props.chapters.every((c) => c.status === CHAPTER_STATUS.DONE));
    const marked = computed(() => props.card.status === STATUS.DONE);
    const kind = computed(() => {
      if (pending.value) return "pending";
      if (allDone.value) return "done";
      if (props.card.source === "ai" && !writtenAny.value && props.next) return "accepted";
      return "";
    });
    const text = computed(() => {
      if (kind.value === "pending") return F.pending;
      if (kind.value === "accepted") return F.accepted;
      if (marked.value) return F.marked;
      const total = props.chapters.reduce((n, c) => n + wordCount(c.body), 0);
      return F.allDone(formatNumber(total));
    });
    const writeLabel = computed(() => F.writeFirst(props.next?.position ?? 1));
    return {
      L: LABELS, F, error, working, kind, text, writeLabel, marked,
      planning,
      adopt: () => {
        planning.value = !props.chapters.length;
        return run(() => props.actions.accept(item())).finally(() => (planning.value = false));
      },
      refuse: () => run(() => props.actions.reject(item())),
      finish: () => run(props.markDone),
    };
  },
  template: `
    <div v-if="kind" class="pl-foot">
      <span class="pl-foot-t">{{ planning ? L.planning : text }}</span>
      <div class="pl-foot-b">
        <template v-if="kind === 'pending'">
          <button type="button" class="pl-link-go" :disabled="working || busy" @click="adopt">{{ L.accept }}</button>
          <button type="button" class="pl-link-no" :disabled="working || busy" @click="refuse">{{ L.suggest.reject }}</button>
        </template>
        <button v-if="(kind === 'pending' || kind === 'accepted') && next" type="button" class="pl-link-go" :disabled="working || busy" @click="$emit('write', next.id)">{{ writeLabel }}</button>
        <button v-if="kind === 'done' && !marked" type="button" class="pl-link-go" :disabled="working" @click="finish">{{ F.markDone }}</button>
      </div>
      <p v-if="error" class="form-error pl-foot-err" role="alert">{{ error }}</p>
    </div>`,
};
