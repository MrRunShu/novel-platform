import { useBusyAction } from "../../busyAction.js";
import { api } from "../../api.js";
import { BEATS } from "../../labels.js";

// "加进节拍表"：把一个还没落库的节拍建议（卡页方向顺带的建议、以后的推演）写进这一卷的节拍表。
// 点了才写；写成已确认的节拍（和作者手写同一个接口），所以不会再有采纳、拒绝。写成功后按钮变灰写"已加进节拍表"，免得点两遍加两个。
// beat 是 {who, place, line_id, kind, goal, conflict, outcome, plant, close_seed_id}；added 在写成功后触发，页面据此刷新。
const FIELDS = ["who", "place", "line_id", "kind", "goal", "conflict", "outcome", "plant", "close_seed_id"];

export default {
  props: {
    novelId: { type: String, required: true },
    volume: { type: String, required: true },
    beat: { type: Object, required: true },
  },
  emits: ["added"],
  data: () => ({ done: false }),
  setup(props) {
    const { busy, error, run } = useBusyAction();
    return { L: BEATS, busy, error, run, body: () => Object.fromEntries(FIELDS.filter((k) => k in props.beat).map((k) => [k, props.beat[k]])) };
  },
  methods: {
    add() {
      return this.run(async () => {
        await api("POST", `/novels/${encodeURIComponent(this.novelId)}/volumes/${encodeURIComponent(this.volume)}/beats`, this.body());
        this.done = true;
        this.$emit("added");
      });
    },
  },
  template: `
    <span class="add-beat">
      <button type="button" class="soft-btn soft-btn--bold" :disabled="busy || done" @click="add">{{ done ? L.added : L.addToBeats }}</button>
      <span v-if="error" class="form-error" role="alert">{{ error }}</span>
    </span>`,
};
