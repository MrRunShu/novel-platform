import { COMMON } from "../labels/base.js";
import { EditInPlace } from "../ui/index.js";
import { PREMISE, VOLUME } from "./labels.js";

const PARTS = ["premise", "ending"];

// 卷纲两句：本卷梗概 → 完结条件。点「修改」原地变成三行的文字框；梗概不能存成空的，完结条件可以。
// save：(哪一句, 新文字) => Promise；抛错留在框里写明原因。
export default {
  components: { EditInPlace },
  props: { volume: { type: Object, required: true }, save: { type: Function, required: true } },
  emits: ["quote"],
  setup: () => ({ PARTS, PREMISE, VOLUME, COMMON }),
  template: `
    <div class="vp-outline"><template v-for="key in PARTS" :key="key">
      <svg v-if="key === 'ending'" class="vp-arrow" width="28" height="16" viewBox="0 0 28 16" aria-hidden="true">
        <path d="M2 8h22M18 2.5 24 8l-6 5.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"></path></svg>
      <div class="vp-part" :class="'vp-part--' + key">
        <div class="vp-parthead"><span class="ui-kick">{{ PREMISE[key] }}</span>
          <span v-if="volume[key].text && volume[key].by === 'ai'" class="ui-kd ui-kd--ai ui-kd--s">{{ COMMON.aiWrote }}</span><span class="ui-sp"></span>
          <button v-if="key === 'premise' && volume.premise.text" type="button" class="ui-lk ui-lk--gray ui-lk--s" @click="$emit('quote', PREMISE[key])">{{ VOLUME.quote }}</button>
          <button type="button" class="ui-lk ui-lk--gray ui-lk--s" :aria-label="VOLUME.edit + PREMISE[key]" @click="$refs[key][0].edit()">{{ volume[key].text ? VOLUME.edit : PREMISE.write }}</button></div>
        <EditInPlace :ref="key" :keep="'volume:' + volume.id + '/' + key" :value="volume[key].text" :label="PREMISE[key]" :save="(text) => save(key, text)" multiline buttons work :required="key === 'premise'">
          <template #view><div class="vp-text" :class="{ 'vp-hint': !volume[key].text }" :title="volume[key].text || null">{{ volume[key].text || PREMISE.noEnding }}</div></template></EditInPlace>
      </div></template></div>`,
};
