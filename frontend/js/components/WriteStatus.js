import { LABELS } from "../labels.js";

// 聊天消息流末尾的写章状态（画布 pl-run*）。status 来自 continuousWrite.js 的 status：
//   kind 'run'：连续写章——一排圆点（每章一个）、进度条、标题、"停止"；写完有"看看结果"，停止后说已写几章、可以接着写；
//   kind 'single'：单章写章——一行"正在写：第 N 章 · 标题"加"停止"。
export default {
  props: { status: { type: Object, required: true } },
  emits: ["stop", "result"],
  setup: () => ({ L: LABELS.run }),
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
      <div class="pl-run-dots">
        <span v-for="(d, i) in status.dots" :key="d.key" class="pl-run-slot">
          <span v-if="i > 0" class="pl-rline" :class="{ on: d.state === 'done' }"></span>
          <span class="pl-rdot" :class="d.state">{{ d.mark }}</span>
        </span>
      </div>
      <div v-if="status.phase === 'running'" class="pl-run-bar"><span class="pl-run-fill" :style="{ width: status.pct + '%' }"></span></div>
      <span class="pl-run-sub">{{ status.sub }}</span>
      <p v-if="status.message" class="pl-run-err">{{ status.message }}</p>
      <div v-if="status.phase === 'done'" class="pl-run-act"><button type="button" class="pl-link-go" @click="$emit('result')">{{ L.result }}</button></div>
    </div>`,
};
