import { ref, watch } from "vue";
import { CHAT_SESSIONS } from "../labels.js";
import { latestOnly } from "../latest.js";
import { actionRoute } from "../nodes.js";

// 固定步骤条（世界观页的开书、整卷页的主线）：聊天顶上一行"第 n 步 / 共 m 步：步名"加"跳过这一步"；走完后换成"进入整卷"的链接。
// flow 是 step 事件的内容（见 chatSession.js 的 flow）；链接的目标由后端给（flow.next.primary），这里只翻成路由。
export default {
  // aria：步骤条的读屏名字，按页面给（世界观页是开书，整卷页是卷纲的固定步骤）
  props: { flow: { type: Object, required: true }, novelId: { type: String, required: true }, busy: Boolean, aria: { type: String, default: CHAT_SESSIONS.flowBarAria } },
  emits: ["skip"],
  setup(props) {
    const to = ref(null);
    const beginResolve = latestOnly();
    watch(
      () => [props.flow.next?.primary, props.novelId],
      async ([primary, novelId]) => {
        const isLatest = beginResolve();
        const route = primary ? await actionRoute(primary, novelId).catch(() => null) : null;
        if (isLatest()) to.value = route;
      },
      { immediate: true },
    );
    return { to, L: CHAT_SESSIONS };
  },
  template: `
    <div class="flowbar" role="status" :aria-label="aria">
      <template v-if="flow.phase === 'done'">
        <span class="flowbar__text">{{ L.flowDone }}</span>
        <router-link v-if="to" class="btn flowbar__go" :to="to">{{ flow.next.primary.label }}</router-link>
      </template>
      <template v-else>
        <span class="flowbar__text" :title="flow.title">{{ L.flowStep(flow.index + 1, flow.total, flow.title) }}</span>
        <button type="button" class="flowbar__skip" :disabled="busy" @click="$emit('skip')">{{ L.flowSkip }}</button>
      </template>
    </div>`,
};
