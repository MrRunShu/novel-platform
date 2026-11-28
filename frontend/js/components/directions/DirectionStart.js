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
    const ask = () => run(dir.ask);
    const target = props.scope.startsWith("card:") ? "card" : "volume";
    return { L: DIRECTIONS, dir, busy, error, ask, target, lines: DIRECTIONS.empty[target] };
  },
  template: `
    <span v-if="variant === 'button'" class="dir-ask">
      <button type="button" class="soft-btn soft-btn--bold" :disabled="busy" @click="ask">{{ busy ? L.asking : again ? L.askAgain : L.ask }}</button>
      <span v-if="error" class="form-error" role="alert">{{ error }}</span>
    </span>
    <div v-else class="dir-start" :class="'dir-start--' + variant">
      <DirectionCards v-if="dir.item.value" :options="dir.item.value.options" :target="target" :pick="(i) => dir.pick(dir.item.value, i)" :clear="() => dir.clear(dir.item.value)" />
      <template v-else>
        <p class="serif dir-start__text">{{ lines[0] }}<br>{{ lines[1] }}</p>
        <button type="button" class="honey" :disabled="busy" @click="ask">{{ busy ? L.asking : L.ask }}</button>
      </template>
      <ErrorNotice v-if="error" :text="error" :on-discard="() => (error = '')" />
    </div>`,
};
