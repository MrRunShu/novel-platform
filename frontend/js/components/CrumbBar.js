// 创作页顶部的路径栏：网文平台 / 书名 / …；crumbs 是 [{text, to?}]，没有 to 的是当前位置。
export default {
  props: { crumbs: { type: Array, default: null } },
  template: `
    <nav class="crumbbar" aria-label="路径">
      <a href="#/">网文平台</a>
      <template v-if="crumbs">
        <template v-for="(c, i) in crumbs" :key="i">
          <span class="crumbbar__sep">/</span>
          <router-link v-if="c.to" :to="c.to">{{ c.text }}</router-link>
          <span v-else class="crumbbar__here">{{ c.text }}</span>
        </template>
      </template>
    </nav>`,
};
