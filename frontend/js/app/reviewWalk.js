import { computed, ref, shallowRef, watch } from "vue";
import { isTip } from "../book/inbox.js";
import { REVIEW } from "../review/labels.js";

export const SKIP = "next"; // 「下一件」：这一件先放着，不是回答

/**
 * 点了「现在看」以后，把一次审核里等他定的几件，一件一件摆到聊天栏里。
 * items 是这一页的待处理（ref）；show(id) 把一件摆到最前，"" 是收起来。
 *   start(审核 id)  从头一件开始，返回有没有可看的
 *   step()          看下一件；没有了就收
 *   stop()          换了页，不看了
 *   dress(卡)       正看着的那一件：写上第几件、共几件，不是最后一件的多一个「下一件」
 * 一开始就数好共几件，定掉一件不会变成「第 1 件，共 2 件」。
 */
export function openWalk({ items, show }) {
  const ids = shallowRef([]);
  const at = ref(0);
  const now = computed(() => ids.value[at.value] || "");
  const nextAt = () => ids.value.findIndex((id, i) => i > at.value && items.value.some((x) => x.id === id));

  function stop() {
    ids.value = [];
    at.value = 0;
  }
  function step() {
    const next = nextAt();
    if (next < 0) stop();
    else at.value = next;
    show(now.value);
  }
  function start(reviewId) {
    ids.value = items.value.filter((x) => x.review === reviewId && !isTip(x)).map((x) => x.id);
    at.value = 0;
    show(now.value);
    return ids.value.length > 0;
  }
  // 这一件定掉了（这里、审核页签、别的窗口都算）：下一件自己补上来
  watch(items, (list) => now.value && !list.some((x) => x.id === now.value) && step());

  const dress = (card) => {
    if (card.id !== now.value) return card;
    const label = REVIEW.nth(card.label, at.value + 1, ids.value.length);
    return { ...card, label, from: "", more: nextAt() < 0 ? [] : [{ key: SKIP, text: REVIEW.next }] };
  };
  return { start, step, stop, dress };
}
