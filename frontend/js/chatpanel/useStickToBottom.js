import { onBeforeUnmount, onMounted, ref } from "vue";

const NEAR = 24; // 往下滚到离底这么近，算回到了最新
const JITTER = 2; // 小于这个的位移当成缩放的零头，不当成作者在滚

// 记录跟到底：内容变长、窗口变矮时，原来在底就还在底；作者往上翻过就一动不动。
// box 是滚动的窗口，content 是里面会变高的那一块。
export function useStickToBottom(box, content) {
  const stuck = ref(true);
  let last = 0;
  const gap = () => box.value.scrollHeight - box.value.scrollTop - box.value.clientHeight;

  function toEnd() {
    stuck.value = true;
    box.value.scrollTop = box.value.scrollHeight;
    last = box.value.scrollTop;
  }
  // 只有「往上走了」才算作者离开。不能只看离底多远：滚动事件来得晚，中间内容又长了，会把自己滚的当成作者滚的
  function onScroll() {
    const now = box.value.scrollTop;
    if (now < last - JITTER && gap() > JITTER) stuck.value = false;
    else if (now > last && gap() < NEAR) stuck.value = true;
    last = now;
  }
  // 作者自己点开、收起一段：他在看这里，变高了也别往下拉
  const release = () => (stuck.value = false);

  const observer = new ResizeObserver(() => {
    if (stuck.value) toEnd();
    else if (gap() <= JITTER) stuck.value = true;
  });
  onMounted(() => {
    observer.observe(box.value);
    observer.observe(content.value);
  });
  onBeforeUnmount(() => observer.disconnect());
  return { stuck, toEnd, release, onScroll };
}
