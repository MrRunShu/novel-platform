import { useBusyAction } from "../../busyAction.js";
import { DIRECTIONS } from "../../labels.js";

// AI 提的三个方向：三张金色虚线框，每张"选这个"，底下"都不要，我自己写"。页面上的方向块和聊天里的方向卡共用。
// target 是 volume | card，只决定"选定后 AI 在做什么"那一句；pick(index)、clear() 由上层给（见 suggestionSession.js），
// 选定后要等几十秒（写卷纲、规划章表）：此时按钮都禁用并显示进行中的话，失败显示后端的原因，方向还在，可以再点。
export default {
  props: {
    options: { type: Array, required: true }, // [{title, desc}]
    target: { type: String, default: "volume" },
    pick: { type: Function, required: true },
    clear: { type: Function, required: true },
  },
  setup(props) {
    const { busy, error, run } = useBusyAction();
    return { L: DIRECTIONS, busy, error, choose: (i) => run(() => props.pick(i)), none: () => run(props.clear) };
  },
  template: `
    <div class="dir" role="group" :aria-label="L.heading">
      <span class="dir__head">{{ L.heading }}</span>
      <div v-for="(o, i) in options" :key="i" class="dir__card">
        <span class="dir__text"><span class="serif dir__title">{{ o.title }}</span><span class="serif dir__desc">{{ o.desc }}</span></span>
        <button type="button" class="honey dir__pick" :disabled="busy" @click="choose(i)">{{ L.pick }}</button>
      </div>
      <p v-if="busy" class="dir__busy" role="status">{{ L.picking[target] }}</p>
      <button type="button" class="soft-btn soft-btn--bold dir__none" :disabled="busy" @click="none">{{ L.none }}</button>
      <p v-if="error" class="form-error" role="alert">{{ error }}</p>
    </div>`,
};
