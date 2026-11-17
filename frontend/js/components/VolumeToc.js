import { computed } from "vue";
import PageToc from "./PageToc.js";
import { volumePath } from "../nodes.js";
import { volumeLabel } from "../format.js";

// 整卷页的目录：各卷的列表（卷名为主，"第N卷"编号小字陪衬），底部新增一卷。
export default {
  components: { PageToc },
  props: {
    novelId: { type: String, required: true },
    volumes: { type: Array, required: true }, // GET /volumes 的 [{id, name, position, ...}]
    current: { type: String, required: true }, // 当前卷 id
    back: { type: String, default: "" },
    adding: Boolean,
  },
  emits: ["add"],
  setup(props) {
    const forward = computed(() => {
      const next = props.volumes[props.volumes.findIndex((v) => v.id === props.current) + 1];
      return next ? volumePath(props.novelId, next.id) : "";
    });
    const rows = computed(() =>
      props.volumes.map((v) => ({ id: v.id, no: volumeLabel(v.position), name: v.name, to: volumePath(props.novelId, v.id) })),
    );
    return { forward, rows, here: computed(() => volumePath(props.novelId, props.current)) };
  },
  template: `
    <PageToc label="卷目录" icon="pen" title="正文创作" :to="here" active :back="back" :forward="forward">
      <router-link v-for="r in rows" :key="r.id" class="toc__row toc__row--forest lit" :to="r.to" :aria-current="r.id === current ? 'page' : null">
        <span>{{ r.name || r.no }}</span>
        <span v-if="r.name" class="toc__no">{{ r.no }}</span>
      </router-link>
      <button type="button" class="toc__add" :disabled="adding" @click="$emit('add')">＋ 新增一卷</button>
    </PageToc>`,
};
