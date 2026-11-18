import { computed, ref } from "vue";
import { api, errorText } from "../api.js";
import { CHAPTER_STATUS, TONE_TAG, chapterHeading, checkParts, toneOf } from "../chapterInfo.js";
import { formatNumber, wordCount } from "../format.js";
import EditableText from "./EditableText.js";

// 聚焦页里的一章：标题（写过的点了进章页）、标签、字数、本章任务、"展开细节"（看得到 / 看不到 / 写章组件）、章末情形；
// 写完的章并排"计划章末"和"实际"（摘要，可改）加检测结果。
// 已写完的章只有摘要能改，任务、章末只读；正在写章（disabled）时什么都不能改。
// 改动交给上层（savePlan 返回 Promise），这里不碰接口，只有"看看写章组件"自己取。
export default {
  components: { EditableText },
  props: {
    chapter: { type: Object, required: true }, // GET chapters 的一项
    base: { type: String, required: true }, // 这张卡的接口路径，取写章组件用
    to: { type: String, required: true }, // 章页的路由
    disabled: Boolean,
    canWrite: Boolean, // 这是下一个要写的待写章：右边有"写这一章"
    savePlan: { type: Function, required: true }, // (fields) => Promise
  },
  emits: ["write", "delete"],
  setup(props) {
    const written = computed(() => props.chapter.status !== CHAPTER_STATUS.PLANNED);
    const done = computed(() => props.chapter.status === CHAPTER_STATUS.DONE);
    const heading = computed(() => chapterHeading(props.chapter.position, props.chapter.title));
    const tag = computed(() => TONE_TAG[toneOf(props.chapter)]);
    const words = computed(() => `${formatNumber(wordCount(props.chapter.body))} 字`);
    const checks = computed(() => checkParts(props.chapter.check));

    const pack = ref(null); // {sections, source}
    const packError = ref("");
    const packBusy = ref(false);
    async function togglePack() {
      if (pack.value) return (pack.value = null);
      packBusy.value = true;
      packError.value = "";
      try {
        pack.value = await api("GET", `${props.base}/chapters/${encodeURIComponent(props.chapter.id)}/bundle`);
      } catch (e) {
        packError.value = errorText(e);
      } finally {
        packBusy.value = false;
      }
    }
    const field = (name) => (text) => props.savePlan({ [name]: text });
    return { written, done, heading, tag, words, checks, pack, packError, packBusy, togglePack, field };
  },
  template: `
    <article class="fchap" :class="{ 'fchap--planned': !written }">
      <header class="fchap__head">
        <router-link v-if="written" class="fchap__title lit" :to="to" :aria-label="'打开' + heading" title="进入这一章">{{ heading }}</router-link>
        <h3 v-else class="fchap__title fchap__title--plain">{{ heading }}</h3>
        <span class="pill-tag" :class="tag.kind && 'pill-tag--' + tag.kind">{{ tag.text }}</span>
        <span v-if="written" class="fchap__words">{{ words }}</span>
        <span class="fchap__acts">
          <button v-if="canWrite" type="button" class="soft-btn soft-btn--deep" :disabled="disabled" @click="$emit('write')">写这一章</button>
          <button type="button" class="soft-btn soft-btn--warm" :disabled="disabled" :title="disabled ? '正在写章，写完再改' : ''" @click="$emit('delete')">删除这一章</button>
        </span>
      </header>

      <div class="fchap__row">
        <span class="fchap__k">本章任务</span>
        <EditableText :value="chapter.task" label="本章任务" placeholder="这一章要发生什么？点这里写" :readonly="disabled || done" :save="field('task')" />
      </div>

      <details class="fchap__more">
        <summary>展开细节</summary>
        <div class="fchap__line"><span class="fchap__k">这一章看得到</span>
          <template v-if="chapter.needs.length"><span v-for="n in chapter.needs" :key="n.ref" class="pill-tag">{{ n.name }}</span></template>
          <span v-else class="fchap__none">没有点名的设定</span>
        </div>
        <div class="fchap__line"><span class="fchap__k">看不到（没发给它）</span>
          <template v-if="chapter.withheld.length"><span v-for="w in chapter.withheld" :key="w.name" class="pill-tag" :title="w.keywords.join('、')">{{ w.name }}（{{ w.type }}）</span></template>
          <span v-else class="fchap__none">没有</span>
        </div>
        <button type="button" class="soft-btn fchap__packbtn" :disabled="packBusy" :aria-expanded="!!pack" @click="togglePack">{{ pack ? '收起写章组件' : '看看写章组件' }}</button>
        <p v-if="packError" class="form-error" role="alert">{{ packError }}</p>
        <div v-if="pack" class="fchap__pack">
          <span class="fchap__packnote">{{ pack.source === 'snapshot' ? '开写时真发给模型的' : '写的时候将要发给模型的' }}</span>
          <div v-for="s in pack.sections" :key="s.key" class="fchap__sec"><b>{{ s.title }}</b><p>{{ s.text }}</p></div>
        </div>
      </details>

      <div class="fchap__pair" :class="{ 'fchap__pair--two': done }">
      <div class="fchap__row fchap__row--end">
        <span class="fchap__k">{{ done ? '计划章末' : '章末情形' }}</span>
        <EditableText :value="chapter.end_state" label="章末情形" placeholder="这一章写到哪里停？点这里写" :readonly="disabled || done" :save="field('end_state')" />
      </div>
      <div v-if="done" class="fchap__row">
        <span class="fchap__k">实际</span>
        <EditableText :value="chapter.summary" label="这一章的摘要" :max="150" placeholder="还没有摘要，点这里写" :readonly="disabled" :save="field('summary')" />
        <span v-if="checks.length" class="fchap__check">{{ checks.join('　') }}</span>
      </div>
      </div>
    </article>`,
};
