import { useBusyAction } from "../../busyAction.js";
import { DIRECTIONS } from "../../labels.js";
import AddBeatButton from "../beats/AddBeatButton.js";

// AI 提的三个方向：三张金色虚线框，每张"选这个"，底下"都不要，我自己写"。页面上的方向块和聊天里的方向卡共用。
// target 是 volume | card，只决定"选定后 AI 在做什么"那一句；pick(index)、clear() 由上层给（见 suggestionSession.js），
// 选定后要等几十秒（写卷纲、规划章表）：此时按钮都禁用并显示进行中的话，失败显示后端的原因，方向还在，可以再点。
// beats（可选）是方向旁边顺带建议的节拍 [{who, place, line_id, kind, goal, …}]，每个带"加进节拍表"（没落库，点了才写）；
// 要画它们就得给 novelId、volume；lineNames 是 {线 id: 线名}，用来写"挂在哪条线"。
export default {
  components: { AddBeatButton },
  props: {
    beats: { type: Array, default: () => [] },
    lineNames: { type: Object, default: () => ({}) },
    novelId: { type: String, default: "" },
    volume: { type: String, default: "" },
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
      <div v-if="beats.length && novelId" class="dir__beats">
        <span class="dir__head">{{ L.suggestedBeats }}</span>
        <div v-for="(b, i) in beats" :key="i" class="dir__beat">
          <span class="dir__beat-text">
            <span class="serif">{{ [b.who, b.place].filter(Boolean).join(' · ') }}{{ b.who || b.place ? '：' : '' }}{{ b.goal }}</span>
            <span v-if="b.conflict || b.outcome" class="dir__beat-sub">{{ [b.conflict && '冲突：' + b.conflict, b.outcome && '结果：' + b.outcome].filter(Boolean).join('；') }}</span>
            <span v-if="b.line_id" class="dir__beat-sub">{{ lineNames[b.line_id] ?? '' }}{{ b.kind ? ' · ' + b.kind : '' }}</span>
          </span>
          <AddBeatButton :novel-id="novelId" :volume="volume" :beat="b" />
        </div>
      </div>
    </div>`,
};
