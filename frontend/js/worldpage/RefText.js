import { computed } from "vue";
import { useWorld } from "./context.js";

// 带引用的一段文字：引用是落在句子里的两段胶囊，点了去它的介绍。
export default {
  props: { text: { type: String, default: "" } },
  setup(props) {
    const { book, openRef } = useWorld();
    const parts = computed(() => book.value.parts(props.text));
    return { parts, openRef };
  },
  template: `<template v-for="(p, i) in parts" :key="i"><button v-if="p.ref" type="button" class="wp-ref" :class="{ 'wp-gone': p.gone }" :disabled="p.gone" :title="p.head + ' ' + p.name" @click="openRef(p.ref, $event)"><span class="wp-c1">{{ p.head }}</span><span class="wp-c2">{{ p.name }}</span></button><span v-else>{{ p.text }}</span></template>`,
};
