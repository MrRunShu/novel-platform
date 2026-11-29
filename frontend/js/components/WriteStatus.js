import { computed } from "vue";
import { LABELS } from "../labels.js";

// 聊天消息流末尾的写章状态（画布 pl-run*）。status 来自 continuousWrite.js 的 status：
//   kind 'run'：连续写章——一排圆点（只画上一章、当前章、下一章三个）、进度条、标题、"停止"；写完有"看看结果"，停止后说已写几章、可以接着写；
//   kind 'single'：单章写章——一行"正在写：第 N 章 · 标题"加"停止"。
export default {
  props: { status: { type: Object, required: true } },
  emits: ["stop", "result"],
  setup(props) {
    // 永远三个槽位：上一章、当前章（focus，固定在中间）、下一章；没有的那一侧留空位，保持左右对称。
    // key 用章 id：章一变，留下的圆点原地缩放（CSS transition），整行淡入由行上的 fade0/fade1 重播。
    const slots = computed(() => {
      const { items, focus } = props.status.dots;
      return [-1, 0, 1].map((offset, i) => {
        const dot = items[focus + offset] ?? null;
        return { key: dot ? dot.key : "void" + i, dot, big: i === 1 && props.status.phase !== "done" }; // 写完时三个都是 ✓，不放大（画布如此）
      });
    });
    return { L: LABELS.run, slots };
  },
  template: `
    <div v-if="status.kind === 'single'" class="row" role="status">
      <div class="row__line">
        <span class="row__text">{{ status.title }}</span>
        <button type="button" class="row__undo" @click="$emit('stop')">{{ L.stop }}</button>
      </div>
    </div>
    <div v-else class="pl-run" role="status">
      <div class="pl-run-h">
        <span class="pl-run-t">{{ status.title }}</span>
        <button v-if="status.phase === 'running'" type="button" class="pl-run-stop" :disabled="status.stopping" @click="$emit('stop')">{{ L.stop }}</button>
      </div>
      <div class="pl-run-dots" :class="'fade' + (status.dots.focus % 2)">
        <template v-for="(s, i) in slots" :key="s.key">
          <span v-if="i > 0" class="pl-rline" :class="{ on: slots[i - 1].dot?.state === 'done', gone: !s.dot || !slots[i - 1].dot }"></span>
          <span class="pl-run-slot">
            <span class="pl-rdotbox">
              <span v-if="s.dot" class="pl-rdot" :class="[s.dot.state, { big: s.big, still: s.big && s.dot.state !== 'cur' }]">{{ s.dot.mark }}</span>
            </span>
          </span>
        </template>
      </div>
      <div v-if="status.phase === 'running'" class="pl-run-bar"><span class="pl-run-fill" :style="{ width: status.pct + '%' }"></span></div>
      <span class="pl-run-sub">{{ status.sub }}</span>
      <p v-if="status.message" class="pl-run-err">{{ status.message }}</p>
      <div v-if="status.phase === 'done'" class="pl-run-act"><button type="button" class="pl-link-go" @click="$emit('result')">{{ L.result }}</button></div>
    </div>`,
};
