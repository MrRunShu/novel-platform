import { PANE } from "../labels/base.js";

// 内容｜聊天两块。各自能收起，收起的一块变成右边 52 宽的竖条，点了两块都开；不能同时收起。
// open：both | main（聊天收起）| chat（内容收起，聊天撑满）。main、chat 两个插槽各放一张卡。
export default {
  props: {
    open: { type: String, default: "both" },
    mainLabel: { type: String, required: true }, // 内容收起后竖条上的字：故事卡、线库、卷纲、世界观
  },
  emits: ["update:open"],
  setup: () => ({ PANE }),
  template: `
    <div class="ui-two">
      <section v-if="open !== 'chat'" class="ui-two__main"><slot name="main" /></section>
      <aside v-if="open !== 'main'" class="ui-two__chat" :class="{ 'ui-two__chat--wide': open === 'chat' }"><slot name="chat" /></aside>
      <aside v-if="open === 'main'" class="ui-card ui-two__rail" :aria-label="PANE.chat">
        <button type="button" class="ui-two__railbtn" :title="PANE.openChat" @click="$emit('update:open', 'both')"><span>{{ PANE.chat }}</span></button>
      </aside>
      <aside v-if="open === 'chat'" class="ui-card ui-two__rail" :aria-label="mainLabel">
        <button type="button" class="ui-two__railbtn" :title="mainLabel" @click="$emit('update:open', 'both')"><span class="ui-serif">{{ mainLabel }}</span></button>
      </aside>
    </div>`,
};
