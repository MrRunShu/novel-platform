import { ref } from "vue";
import { Capsule, EditInPlace, Glyph } from "../ui/index.js";
import { CHAPTER_OUTLINE } from "./labels.js";

// 一章的章纲：一段能直接改的文字（写这一章时 AI 照它写），下面是程序算出来的「用到的设定」「这一章不发的东西」、
// 写完后才有的「用了哪些写作技巧」（点一个原地展开看做法），最下折着「交给 AI 的材料」。
// 改章纲是 save(新文字) => Promise；点设定、点材料发 go，带引用。
export default {
  components: { Capsule, EditInPlace, Glyph },
  props: {
    chapterId: { type: String, required: true },
    story: { type: String, default: "" },
    written: Boolean, // 这一章写过了（写过才有技巧）
    needs: { type: Array, default: () => [] }, // [{ ref, head, name }]
    withheld: { type: Array, default: () => [] }, // [{ ref, head, name }]
    techniques: { type: Array, default: () => [] }, // [{ name, how }]；旧章只有名字，how 为空就不能展开
    materials: { type: Array, default: () => [] }, // [{ label, text, link（引用） }]
    save: { type: Function, required: true },
  },
  emits: ["go"],
  setup() {
    const openTech = ref(-1);
    const materialsOpen = ref(false);
    return { openTech, materialsOpen, CHAPTER_OUTLINE };
  },
  template: `
    <div class="cp-co">
      <div class="cp-co__sec">
        <span class="cp-lab">{{ CHAPTER_OUTLINE.story }}<span class="cp-co__hint">{{ CHAPTER_OUTLINE.storyHint }}</span></span>
        <EditInPlace class="cp-co__story" :keep="'chapter:' + chapterId + '/story'" :value="story" :label="CHAPTER_OUTLINE.story" :placeholder="CHAPTER_OUTLINE.storyEmpty" :save="save" multiline buttons work>
          <span class="cp-co__storytext" :class="{ 'cp-co__storytext--empty': !story }">{{ story || CHAPTER_OUTLINE.storyEmpty }}</span></EditInPlace>
      </div>
      <div class="cp-co__two">
        <div class="cp-co__sec"><span class="cp-lab">{{ CHAPTER_OUTLINE.needs }}</span>
          <div class="cp-co__chips"><Capsule v-for="t in needs" :key="t.ref" :head="t.head" :name="t.name" @click="$emit('go', t.ref)" /><span v-if="!needs.length" class="cp-co__none">{{ CHAPTER_OUTLINE.none }}</span></div></div>
        <div class="cp-co__sec"><span class="cp-lab">{{ CHAPTER_OUTLINE.withheld }}</span>
          <div class="cp-co__chips"><Capsule v-for="t in withheld" :key="t.ref" :head="t.head" :name="t.name" /><span v-if="!withheld.length" class="cp-co__none">{{ CHAPTER_OUTLINE.none }}</span></div></div>
      </div>
      <div class="cp-co__sec">
        <span class="cp-lab">{{ CHAPTER_OUTLINE.techniques }}<span v-if="techniques.some((t) => t.how)" class="cp-co__hint">{{ CHAPTER_OUTLINE.techniquesHint }}</span></span>
        <span v-if="!techniques.length" class="cp-co__none">{{ written ? CHAPTER_OUTLINE.noneUsed : CHAPTER_OUTLINE.noTechniques }}</span>
        <div class="cp-co__techs">
          <div v-for="(t, i) in techniques" :key="i" class="cp-tech" :class="{ 'cp-tech--on': openTech === i }">
            <button v-if="t.how" type="button" class="cp-tech__head" :aria-expanded="openTech === i" @click="openTech = openTech === i ? -1 : i"><Glyph name="down" :class="{ 'cp-turn': openTech !== i }" />
              <span>{{ t.name }}</span></button>
            <span v-else class="cp-tech__head cp-tech__head--plain">{{ t.name }}</span>
            <div v-if="openTech === i" class="cp-tech__how">{{ t.how }}</div>
          </div>
        </div>
      </div>
      <div class="cp-fold">
        <button type="button" class="cp-fold__head" :aria-expanded="materialsOpen" @click="materialsOpen = !materialsOpen">
          <Glyph name="down" :class="{ 'cp-turn': !materialsOpen }" /><b>{{ CHAPTER_OUTLINE.materials }}</b><span class="ui-pm ui-one">{{ CHAPTER_OUTLINE.materialsHint }}</span></button>
        <div v-if="materialsOpen" class="cp-fold__body">
          <span v-if="!materials.length" class="cp-co__none">{{ CHAPTER_OUTLINE.none }}</span>
          <component :is="m.link ? 'button' : 'div'" v-for="(m, i) in materials" :key="i" :type="m.link ? 'button' : null" class="cp-kv" @click="m.link && $emit('go', m.link)">
            <span class="cp-lab">{{ m.label }}</span><span class="cp-kv__text">{{ m.text }}</span></component>
        </div>
      </div>
    </div>`,
};
