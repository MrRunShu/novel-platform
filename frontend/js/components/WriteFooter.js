import { computed } from "vue";
import { formatNumber } from "../format.js";
import WriteIdea from "./WriteIdea.js";

// 内容区底部的操作条，随状态变：准备中和写作中是小金点 + 进度 + 停止（准备中还没有字数）；写完是重写 + 字数 + 写下一章。
// 点"写下一章"先问一句本章要求（WriteIdea），交出去才算开始。
export default {
  components: { WriteIdea },
  props: {
    mode: { type: String, required: true }, // preparing | writing | done
    words: { type: Number, default: 0 },
    target: { type: Number, default: null },
    canNext: Boolean, // 这是最后一章，下一章可以接着写
    busy: Boolean, // 另一次写章正在进行
    asking: Boolean, // 正在问"本章要求"
  },
  emits: ["stop", "rewrite", "ask", "start-next", "cancel"],
  setup(props) {
    const percent = computed(() => (props.target ? Math.min(100, Math.round((props.words / props.target) * 100)) : 0));
    return { percent, formatNumber };
  },
  template: `
    <div v-if="mode === 'writing' || mode === 'preparing'" class="wbar">
      <span class="dotlive"></span>
      <span class="wbar__now">{{ mode === 'preparing' ? '准备中' : '正在写' }}</span>
      <div v-if="target && mode === 'writing'" class="bar wbar__bar" role="progressbar" :aria-valuenow="percent" aria-valuemin="0" aria-valuemax="100"><div class="bar__fill" :style="{ width: percent + '%' }"></div></div>
      <span v-if="mode === 'writing'" class="wbar__count">已写 {{ formatNumber(words) }} 字<template v-if="target"> / 约 {{ formatNumber(target) }} 字</template></span>
      <button type="button" class="soft-btn soft-btn--bold wbar__stop" @click="$emit('stop')"><span class="wbar__square"></span>停止</button>
    </div>

    <div v-else-if="asking" class="wbar wbar--ask"><WriteIdea @start="$emit('start-next', $event)" @cancel="$emit('cancel')" /></div>

    <div v-else class="wbar wbar--done">
      <button type="button" class="soft-btn soft-btn--bold" :disabled="busy" @click="$emit('rewrite')">重写</button>
      <span class="wbar__right">
        <span class="wbar__count">共 {{ formatNumber(words) }} 字</span>
        <button v-if="canNext" type="button" class="btn" :disabled="busy" @click="$emit('ask')">写下一章</button>
      </span>
    </div>`,
};
