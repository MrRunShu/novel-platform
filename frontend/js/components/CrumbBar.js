// 创作页顶部的路径栏：网文平台 / 书名 / …；crumbs 是 [{text, to?}]，没有 to 的是当前位置。
import { novels, UNTITLED } from "../stores/novel.js";
import Icon from "./Icon.js";

export default {
  components: { Icon },
  props: {
    crumbs: { type: Array, default: null },
    onBack: Function, // 给了就在最左边多一个圆形返回箭头（页面里还有一层，如整卷页的节拍表）
    backLabel: { type: String, default: "返回" },
  },
  setup() {
    // 各页面包屑取书名的旧写法（直接取书列表里的原名）可能是空串，所以空名统一由这里兜底成"未命名"，各页不用各自处理
    // 书列表还没拉到时留空，免得有名的书闪一下"未命名"
    const shown = (c) => c.text || (novels.loaded ? UNTITLED : "");
    const untitled = (c) => shown(c) === UNTITLED;
    return { shown, untitled };
  },
  template: `
    <nav class="crumbbar" aria-label="路径">
      <button v-if="onBack" type="button" class="crumbbar__back" :aria-label="backLabel" :title="backLabel" @click="onBack"><Icon name="back" :size="20" :stroke="2.2" /></button>
      <a class="crumbbar__root" href="#/">网文平台</a>
      <template v-if="crumbs">
        <template v-for="(c, i) in crumbs" :key="i">
          <span class="crumbbar__sep">/</span>
          <router-link v-if="c.to" :to="c.to" :title="shown(c)" :class="{ untitled: untitled(c) }">{{ shown(c) }}</router-link>
          <span v-else class="crumbbar__here" :title="shown(c)">{{ shown(c) }}</span>
        </template>
      </template>
    </nav>`,
};
