import { reactive } from "vue";
import ChatDock from "../chatpanel/ChatDock.js";
import { providePanel } from "../chatpanel/panelContext.js";
import { COMMON } from "../labels/base.js";
import { useTask } from "../ui/index.js";
import { DESK } from "./labels.js";

// 一页的内容，右边放等作者处理的卡（和聊天里等处理的是同一种）；什么都没有时右边不占地方。
// busy：AI 正在干的一件活 { text }，给一行字和「停止」。
export default {
  components: { ChatDock },
  props: {
    cards: { type: Array, required: true },
    act: { type: Function, required: true }, // (card, 回答) => Promise
    pinned: { type: Object, default: null },
    busy: { type: Object, default: null },
    stop: { type: Function, default: null },
    go: { type: Function, required: true },
    shelf: { type: Object, default: null },
  },
  emits: ["inbox"],
  setup(props) {
    providePanel({ go: props.go, shelf: props.shelf });
    return { stopping: reactive(useTask()), COMMON, DESK };
  },
  template: `
    <div class="ui-two">
      <section class="ui-two__main"><slot /></section>
      <aside v-if="cards.length || busy" class="ui-two__chat"><div class="ui-card ch app-desk" :aria-label="DESK.label">
        <div v-if="busy" class="app-busy" role="status"><i class="cp-gold" aria-hidden="true"></i><span>{{ stopping.error || busy.text }}</span>
          <button type="button" class="ui-b2 ui-b2--s" :disabled="!!stopping.busy" @click="stopping.run(stop)">{{ COMMON.stop }}</button></div>
        <ChatDock :cards="cards" :act="act" :pinned="pinned" @inbox="$emit('inbox')" /></div></aside>
    </div>`,
};
