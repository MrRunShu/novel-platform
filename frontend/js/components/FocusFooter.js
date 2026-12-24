import { computed, ref, watch } from "vue";
import ConfirmDialog from "./ConfirmDialog.js";
import ReviewList from "./ReviewList.js";
import { errorText } from "../api.js";
import { CHAPTER_STATUS } from "../chapterInfo.js";
import { formatNumber, wordCount } from "../format.js";
import { LABELS, REVIEW } from "../labels.js";
import { STATUS } from "../status.js";

// 聚焦页脚（画布 pl-foot），按卡的状态出现一种：
//   还没被认可（pending 为 new / replan）：采纳这张卡 / 拒绝 / 写第 N 章；
//   AI 建的卡已采纳、一章还没写：已采纳，写第 N 章；
//   所有章都写完：没并入时是「审核：开／关」和「并入正文」，点并入先跑检查，弹窗里列出审核清单（只提示，不拦），
//   每条可以去改、忽略、记成伏笔、补一张故事卡；作者点「并入」／「仍然并入」才并；忽略只在这一次弹窗里有效；
//   已并入时只写「已并入正文」。正文一变后端自动退回，这里又变回按钮。
// 采纳、拒绝和聊天里的建议卡是同一套（suggestionActions），由上层传进来；"写第 N 章"就是认可并开始写（后端写章时认可），交给上层。
const F = LABELS.foot;

export default {
  components: { ConfirmDialog, ReviewList },
  props: {
    card: { type: Object, required: true }, // GET 卡：id、title、status、source、pending、story、preview、endpoint
    chapters: { type: Array, required: true },
    next: { type: Object, default: null }, // 下一个要写的待写章
    busy: Boolean, // 正在写章
    actions: { type: Object, required: true }, // suggestionActions 的 {accept, reject}
    // 并入正文这一套要调的动作，都返回 Promise：check() {review_on, items, ai_error}、merge()、reviewOn() {on}、
    // setReviewOn(on) {on}、plantSeed({what, planted, chapter_id?})、insertCard({title, story})（建好后换到新卡页）、goChapter(章 id)
    mergeActions: { type: Object, required: true },
  },
  emits: ["write"],
  setup(props) {
    const error = ref("");
    const working = ref(false);
    const planning = ref(false); // 采纳一张还没有章的点子卡：此时才规划，要等一会
    const checked = ref(null); // 并入检查的结果：{items, ai_error}；有值时弹窗开着
    const checking = ref(false);
    const reviewOn = ref(null); // 全书的审核开关；还没取到时不显示
    const merging = ref(false);
    const acting = ref(null); // 清单里正在做的那一下：{key, action}
    const mergeError = ref("");
    async function run(action) {
      working.value = true;
      error.value = "";
      try {
        await action();
      } catch (e) {
        error.value = errorText(e);
      } finally {
        working.value = false;
      }
    }
    // 聊天里的建议卡一项该有的样子
    const item = () => ({
      card_id: props.card.id,
      title: props.card.title,
      one_line: props.card.story || props.card.preview,
      chapters: props.chapters.map((c) => c.task),
      endpoint: props.card.endpoint,
      state: props.card.pending,
    });

    const pending = computed(() => ["new", "replan"].includes(props.card.pending));
    const writtenAny = computed(() => props.chapters.some((c) => c.status !== CHAPTER_STATUS.PLANNED));
    const allDone = computed(() => props.chapters.length > 0 && props.chapters.every((c) => c.status === CHAPTER_STATUS.DONE));
    const merged = computed(() => props.card.status === STATUS.MERGED);
    const kind = computed(() => {
      if (pending.value) return "pending";
      if (allDone.value) return "done";
      if (props.card.source === "ai" && !writtenAny.value && props.next) return "accepted";
      return "";
    });
    const text = computed(() => {
      if (kind.value === "pending") return F.pending;
      if (kind.value === "accepted") return F.accepted;
      if (merged.value) return F.merged;
      const total = props.chapters.reduce((n, c) => n + wordCount(c.body), 0);
      return F.allDone(formatNumber(total));
    });
    const writeLabel = computed(() => F.writeFirst(props.next?.position ?? 1));
    const hinted = computed(() => !!checked.value && (checked.value.items.length > 0 || !!checked.value.ai_error));
    // 清单空了不等于没问题：可能是作者全忽略了，也可能审核关着、AI 根本没看
    const emptyNote = computed(() => {
      if (checked.value?.found) return F.mergeIgnored;
      return checked.value?.review_on ? F.mergeClean : F.mergeOff;
    });
    const offerMerge = computed(() => kind.value === "done" && !merged.value);
    watch(
      offerMerge,
      (offer) => offer && run(async () => (reviewOn.value = (await props.mergeActions.reviewOn()).on)),
      { immediate: true },
    );
    async function confirmMerge() {
      merging.value = true;
      mergeError.value = "";
      try {
        await props.mergeActions.merge();
        checked.value = null;
      } catch (e) {
        mergeError.value = errorText(e);
      } finally {
        merging.value = false;
      }
    }
    const ignore = (item) => (checked.value.items = checked.value.items.filter((x) => x !== item));
    async function act(item, action, request) {
      if (acting.value) return;
      acting.value = { key: item.key, action };
      mergeError.value = "";
      try {
        await request();
      } catch (e) {
        mergeError.value = errorText(e);
      } finally {
        acting.value = null;
      }
    }
    // 「像伏笔」是正文里已经写出来了（已埋在这一章）；「缺前提」是前面还缺的交代（计划中，不挂章）
    const plant = (item) =>
      act(item, "plant", async () => {
        const planted = item.kind === "foreshadow";
        await props.mergeActions.plantSeed({ what: item.seed, planted, ...(planted ? { chapter_id: item.chapter_id } : {}) });
        item.planted = true;
      });
    const insert = (item) =>
      act(item, "insert", async () => {
        await props.mergeActions.insertCard(item.card);
        checked.value = null;
      });
    // 补卡要几十秒，这期间不让关弹窗：关了会以为没在做，再点一次就建两张
    const cancelMerge = () => acting.value || (checked.value = null);
    const fix = (item) => {
      checked.value = null;
      props.mergeActions.goChapter(item.chapter_id);
    };
    return {
      L: LABELS, F, R: REVIEW, error, working, kind, text, writeLabel, offerMerge,
      planning, checked, checking, reviewOn, hinted, emptyNote, merging, acting, mergeError, confirmMerge, cancelMerge, ignore, plant, insert, fix,
      toggleReview: () => run(async () => (reviewOn.value = (await props.mergeActions.setReviewOn(!reviewOn.value)).on)),
      adopt: () => {
        planning.value = !props.chapters.length;
        return run(() => props.actions.accept(item())).finally(() => (planning.value = false));
      },
      refuse: () => run(() => props.actions.reject(item())),
      startMerge: () =>
        run(async () => {
          mergeError.value = "";
          checking.value = true;
          try {
            const result = await props.mergeActions.check();
            reviewOn.value = result.review_on;
            checked.value = { review_on: result.review_on, found: result.items.length, ai_error: result.ai_error, items: result.items.map((x, key) => ({ ...x, key, planted: false })) };
          } finally {
            checking.value = false;
          }
        }),
    };
  },
  template: `
    <div v-if="kind" class="pl-foot">
      <span class="pl-foot-t">{{ planning ? L.planning : text }}</span>
      <div class="pl-foot-b">
        <template v-if="kind === 'pending'">
          <button type="button" class="pl-link-go" :disabled="working || busy" @click="adopt">{{ L.accept }}</button>
          <button type="button" class="pl-link-no" :disabled="working || busy" @click="refuse">{{ L.suggest.reject }}</button>
        </template>
        <button v-if="(kind === 'pending' || kind === 'accepted') && next" type="button" class="pl-link-go" :disabled="working || busy" @click="$emit('write', next.id)">{{ writeLabel }}</button>
        <template v-if="offerMerge">
          <button v-if="reviewOn !== null" type="button" class="pl-link-no" :aria-pressed="reviewOn" :disabled="working || busy" @click="toggleReview">{{ R.switch(reviewOn) }}</button>
          <button type="button" class="pl-link-go" :disabled="working || busy" @click="startMerge">{{ checking ? F.merging : F.merge }}</button>
        </template>
      </div>
      <p v-if="error" class="form-error pl-foot-err" role="alert">{{ error }}</p>
      <ConfirmDialog v-if="checked" class="dialog--review" :title="F.mergeAsk" :confirm-label="hinted ? F.mergeAnyway : F.mergeOk" :cancel-label="acting ? '' : F.mergeLater"
                     :busy="merging || !!acting" :error="mergeError" @confirm="confirmMerge" @cancel="cancelMerge">
        <ReviewList :items="checked.items" :acting="acting" @fix="fix" @ignore="ignore" @plant="plant" @insert="insert" />
        <p v-if="acting && acting.action === 'insert'" class="dialog__text" role="status">{{ R.insertWait }}</p>
        <p v-if="checked.ai_error" class="dialog__text">{{ checked.ai_error }}</p>
        <p v-if="!hinted" class="dialog__text">{{ emptyNote }}</p>
      </ConfirmDialog>
    </div>`,
};
