import { computed, ref } from "vue";
import NameForm from "./NameForm.js";
import PageToc from "./PageToc.js";
import { volumePath } from "../nodes.js";
import { volumeTitle } from "../format.js";
import { VOLUME_PAGE } from "../labels.js";

// 整卷页的目录：各卷的列表（只写卷名），底部新增一卷。
export default {
  components: { NameForm, PageToc },
  props: {
    novelId: { type: String, required: true },
    volumes: { type: Array, required: true }, // GET /volumes 的 [{id, name, ...}]
    current: { type: String, required: true }, // 当前卷 id
    back: { type: String, default: "" },
    add: { type: Function, required: true }, // (梗概, 卷名) => Promise
  },
  setup(props) {
    const adding = ref(false);
    const forward = computed(() => {
      const next = props.volumes[props.volumes.findIndex((v) => v.id === props.current) + 1];
      return next ? volumePath(props.novelId, next.id) : "";
    });
    const rows = computed(() => props.volumes.map((v) => ({ id: v.id, name: volumeTitle(v), to: volumePath(props.novelId, v.id) })));
    return { adding, forward, rows, here: computed(() => volumePath(props.novelId, props.current)), V: VOLUME_PAGE };
  },
  template: `
    <PageToc label="卷目录" icon="pen" title="正文创作" :to="here" active :back="back" :forward="forward">
      <router-link v-for="r in rows" :key="r.id" class="toc__row toc__row--forest lit" :to="r.to" :aria-current="r.id === current ? 'page' : null">
        <span class="toc__label" :title="r.name">{{ r.name }}</span>
      </router-link>
      <NameForm v-if="adding" :name-placeholder="V.premiseHolder" :body-placeholder="V.nameHolder" :submit-label="V.add" :submit="add" @done="adding = false" @cancel="adding = false" />
      <button v-else type="button" class="toc__add" @click="adding = true">＋ 新增一卷</button>
    </PageToc>`,
};
