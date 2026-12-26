import { computed } from "vue";
import { COMMON } from "../labels/base.js";
import { Dialog, EditInPlace } from "../ui/index.js";
import { CELLS, PREMISE, VOLUME } from "./labels.js";

const ON_PAGE = ["premise", "ending"]; // 这两格一直摆在页面上

// 整份卷纲：除了页面上那两句，AI 推这一卷时还照着这几格。平时收着，点「展开卷纲」才看；每一格都能改，清空就当没写过。
// save：(哪一格, 新文字) => Promise；抛错留在框里写明原因。
export default {
  components: { Dialog, EditInPlace },
  props: { volume: { type: Object, required: true }, save: { type: Function, required: true } },
  emits: ["close"],
  setup: (props) => ({ cells: computed(() => Object.entries(props.volume.cells).filter(([key]) => !ON_PAGE.includes(key)).map(([key, cell]) => ({ key, ...cell }))), CELLS, COMMON, PREMISE, VOLUME }),
  template: `
    <Dialog :title="CELLS.title" :width="640" @close="$emit('close')">
      <div class="fm-hint">{{ CELLS.about }}</div>
      <div class="vp-planlist" data-scroll="list"><div v-for="c in cells" :key="c.key" class="vp-planrow" :data-cell="c.key">
        <div class="vp-parthead"><span class="ui-kick">{{ c.title }}</span>
          <span v-if="c.text && c.by === 'ai'" class="ui-kd ui-kd--ai ui-kd--s">{{ VOLUME.aiWrote }}</span>
          <span v-if="c.stale" class="ui-kd ui-kd--s" :title="CELLS.staleTip">{{ CELLS.stale }}</span><span class="ui-sp"></span>
          <button type="button" class="ui-lk ui-lk--gray ui-lk--s" :aria-label="VOLUME.edit + c.title" @click="$refs[c.key][0].edit()">{{ c.text ? VOLUME.edit : PREMISE.write }}</button></div>
        <EditInPlace :ref="c.key" :keep="'volume:' + volume.id + '/' + c.key" :value="c.text" :label="c.title" :save="(text) => save(c.key, text)" multiline buttons work>
          <template #view><div class="vp-plantext" :class="{ 'vp-hint': !c.text }">{{ c.text || CELLS.empty }}</div></template></EditInPlace></div></div>
      <div class="fm-acts"><span class="ui-sp"></span><button type="button" class="ui-b2" @click="$emit('close')">{{ COMMON.close }}</button></div>
    </Dialog>`,
};
