import { computed, ref, watch } from "vue";
import ConfirmDialog from "./ConfirmDialog.js";
import LineRail from "./lines/LineRail.js";
import LineBars from "./lines/LineBars.js";
import PageToc from "./PageToc.js";
import { volumePath } from "../nodes.js";
import { addVolumeMessage, volumeLabel } from "../format.js";
import { BEATS } from "../labels.js";

// 整卷页的目录：各卷的列表（卷名为主，"第N卷"编号小字陪衬），底部新增一卷。
export default {
  components: { ConfirmDialog, LineBars, LineRail, PageToc },
  props: {
    novelId: { type: String, required: true },
    volumes: { type: Array, required: true }, // GET /volumes 的 [{id, name, position, ...}]
    current: { type: String, required: true }, // 当前卷 id
    back: { type: String, default: "" },
    adding: Boolean,
    lineIds: { type: Array, default: () => [] }, // 这一卷涉及的线
    lib: Boolean, // 线库栏开着；控制台的"＋ 加一条线"也从外面把它打开（v-model:lib）
    beats: Boolean, // 中间的内容区现在是节拍表：目录里的"节拍表"按钮高亮（节拍表换的是内容区，目录这一栏不动）
  },
  emits: ["add", "lines-saved", "update:lib", "open-beats"],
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
    // 点最下面的"线库"，这一整栏换成线库（同一个位置、同样宽，不挤别的组件）
    const lib = ref(props.lib);
    watch(() => props.lib, (v) => (lib.value = v));
    watch(lib, (v) => emit("update:lib", v));
    const consolePath = computed(
      () => `/novels/${encodeURIComponent(props.novelId)}/volumes/${encodeURIComponent(props.current)}/console`,
    );
    const rows = computed(() =>
      props.volumes.map((v) => ({ id: v.id, no: volumeLabel(v.position), name: v.name, to: volumePath(props.novelId, v.id) })),
    );
    return { L: BEATS, asking, addMessage, confirmAdd, forward, rows, lib, consolePath, here: computed(() => volumePath(props.novelId, props.current)) };
  },
  template: `
    <LineRail v-if="lib" :key="current" :novel-id="novelId" mode="volume" :selected="lineIds" :endpoint="consolePath" @close="lib = false" @saved="$emit('lines-saved')" />
    <PageToc v-else label="卷目录" icon="pen" title="正文创作" :to="here" active :back="back" :forward="forward">
      <router-link v-for="r in rows" :key="r.id" class="toc__row toc__row--forest lit" :to="r.to" :aria-current="r.id === current ? 'page' : null">
        <span class="toc__label" :title="r.name || r.no">{{ r.name || r.no }}</span>
        <span v-if="r.name" class="toc__no">{{ r.no }}</span>
      </router-link>
      <button type="button" class="toc__add" :disabled="adding" @click="asking = true">＋ 新增一卷</button>
      <button type="button" class="toc__beats" :aria-pressed="beats" :aria-label="L.open" @click="$emit('open-beats')">{{ L.name }}</button>
      <button type="button" class="toc__lib" @click="lib = true"><LineBars />线库</button>
      <ConfirmDialog v-if="asking" title="新增一卷？" :message="addMessage" confirm-label="新增" @confirm="confirmAdd" @cancel="asking = false" />
    </PageToc>`,
};
