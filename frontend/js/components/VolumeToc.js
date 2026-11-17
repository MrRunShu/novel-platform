import { computed, ref } from "vue";
import ConfirmDialog from "./ConfirmDialog.js";
import PageToc from "./PageToc.js";
import { volumePath } from "../nodes.js";
import { addVolumeMessage, volumeLabel } from "../format.js";

// 整卷页的目录：各卷的列表（卷名为主，"第N卷"编号小字陪衬），底部新增一卷。
export default {
  components: { ConfirmDialog, PageToc },
  props: {
    novelId: { type: String, required: true },
    volumes: { type: Array, required: true }, // GET /volumes 的 [{id, name, position, ...}]
    current: { type: String, required: true }, // 当前卷 id
    back: { type: String, default: "" },
    adding: Boolean,
  },
  emits: ["add"],
  setup(props, { emit }) {
    // 点"＋ 新增一卷"先确认，免得误触
    const asking = ref(false);
    const addMessage = computed(() => addVolumeMessage(props.volumes));
    const confirmAdd = () => {
      if (!asking.value) return; // 对话框关闭前的重复确认不再新增
      asking.value = false;
      emit("add");
    };
    const forward = computed(() => {
      const next = props.volumes[props.volumes.findIndex((v) => v.id === props.current) + 1];
      return next ? volumePath(props.novelId, next.id) : "";
    });
    const rows = computed(() =>
      props.volumes.map((v) => ({ id: v.id, no: volumeLabel(v.position), name: v.name, to: volumePath(props.novelId, v.id) })),
    );
    return { asking, addMessage, confirmAdd, forward, rows, here: computed(() => volumePath(props.novelId, props.current)) };
  },
  template: `
    <PageToc label="卷目录" icon="pen" title="正文创作" :to="here" active :back="back" :forward="forward">
      <router-link v-for="r in rows" :key="r.id" class="toc__row toc__row--forest lit" :to="r.to" :aria-current="r.id === current ? 'page' : null">
        <span>{{ r.name || r.no }}</span>
        <span v-if="r.name" class="toc__no">{{ r.no }}</span>
      </router-link>
      <button type="button" class="toc__add" :disabled="adding" @click="asking = true">＋ 新增一卷</button>
      <ConfirmDialog v-if="asking" title="新增一卷？" :message="addMessage" confirm-label="新增" @confirm="confirmAdd" @cancel="asking = false" />
    </PageToc>`,
};
