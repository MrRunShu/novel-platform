import { ref } from "vue";
import { api } from "../../api.js";
import { useBusyAction } from "../../busyAction.js";
import { DIRECTIONS } from "../../labels.js";
import { useDirections } from "../../suggestionSession.js";
import DirectionCards from "./DirectionCards.js";
import ErrorNotice from "../ErrorNotice.js";

// "✦ 让 AI 提几个方向"的入口，空卷和空卡共用（卷纲、故事卡走同一套：提方向 -> 选一个 -> 建议 -> 采纳）。
// 三种样子：block 是整卷页没有卷纲时的空状态块，console 放在卡纲控制台里（卡没有内容时），button 只是一个小按钮
// （已有卷纲时放在卷纲控制台顶栏，写"重新提方向"，方向出来后显示在聊天里）。
// block 和 console 在已经有方向时直接变成三张方向卡；点按钮要等几十秒，进行中禁用，失败显示后端的话。
// scope 是 volume:<卷 id> 或 card:<卡 id>；changed() 是选定方向后页面要重新取数据（卡有了章表）。
// 空卡（console 且 target 是 card）提方向前会写一行"会参考：…"；节拍表为空时 AI 顺带建议几个节拍，随方向卡一起列在下面，
// 作者点"加进节拍表"才写进去（只存在这次响应里，页面刷新就没了）。建议里挂的线只有 id，名字从线库取。
export default {
  components: { DirectionCards, ErrorNotice },
  props: {
    novelId: { type: String, required: true },
    volume: { type: String, required: true },
    scope: { type: String, required: true },
    variant: { type: String, default: "block" }, // block | console | button
    again: Boolean, // 已有卷纲：按钮写"重新提方向"
  },
  emits: ["changed"],
  setup(props, { emit }) {
    const dir = useDirections(() => ({ novelId: props.novelId, volume: props.volume, scope: props.scope }), { changed: () => emit("changed"), leave() {} });
    const { busy, error, run } = useBusyAction();
    const target = props.scope.startsWith("card:") ? "card" : "volume";
    const beats = ref([]);
    const lineNames = ref({});
    const ask = () =>
      run(async () => {
        const res = await dir.ask();
        beats.value = res?.beats ?? [];
        if (beats.value.some((b) => b.line_id)) {
          const all = await api("GET", `/novels/${encodeURIComponent(props.novelId)}/lines`).catch(() => []);
          lineNames.value = Object.fromEntries(all.map((l) => [l.id, l.name]));
        }
      });
    return { L: DIRECTIONS, dir, busy, error, ask, target, beats, lineNames, lines: DIRECTIONS.empty[target] };
  },
  template: `
    <span v-if="variant === 'button'" class="dir-ask">
      <button type="button" class="soft-btn soft-btn--bold" :disabled="busy" @click="ask">{{ busy ? L.asking : again ? L.askAgain : L.ask }}</button>
      <span v-if="error" class="form-error" role="alert">{{ error }}</span>
    </span>
    <div v-else class="dir-start" :class="'dir-start--' + variant">
      <DirectionCards v-if="dir.item.value" :options="dir.item.value.options" :target="target" :pick="(i) => dir.pick(dir.item.value, i)" :clear="() => dir.clear(dir.item.value)"
                      :beats="beats" :line-names="lineNames" :novel-id="novelId" :volume="volume" />
      <template v-else>
        <p class="serif dir-start__text">{{ lines[0] }}<br>{{ lines[1] }}</p>
        <button type="button" class="honey" :disabled="busy" @click="ask">{{ busy ? L.asking : L.ask }}</button>
        <p v-if="variant === 'console' && target === 'card'" class="dir-start__refer">{{ L.refer }}</p>
      </template>
      <ErrorNotice v-if="error" :text="error" :on-discard="() => (error = '')" />
    </div>`,
};
