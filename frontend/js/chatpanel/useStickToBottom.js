import { onBeforeUnmount, onMounted, ref } from "vue";

const NEAR = 24; // 往下滚到离底这么近，算回到了最新
const JITTER = 2; // 小于这个的位移当成缩放的零头
const GLIDE = 800; // 毫秒：拨完滚轮、按完键、松开手指，还会滑这么久

// 记录跟到底：内容变长、窗口变矮时，原来在底就还在底；作者往上翻过就一动不动。
// box 是滚动的窗口，content 是里面会变高的那一块。返回的 onHand、onGrab、onScroll 接到 box 的事件上。
export function useStickToBottom(box, content) {
  const stuck = ref(true);
  let last = 0;
  let touched = -GLIDE; // 作者上一次动滚轮、手指、键盘的时刻
  let dragging = false; // 正拖着滚动条
  const gap = () => box.value.scrollHeight - box.value.scrollTop - box.value.clientHeight;

  function toEnd() {
    stuck.value = true;
    box.value.scrollTop = box.value.scrollHeight;
    last = box.value.scrollTop;
  }
  // 往上走了，又是作者动的手，才算他离开。下面的卡收走、「正在想」那一行没了，浏览器自己也会把位置往上挪，
  // 新的一行紧接着又补上来，光看位置和他往上翻一模一样：那时候接着跟到底
  function onScroll() {
    const now = box.value.scrollTop;
    const byHand = dragging || performance.now() - touched < GLIDE;
    if (byHand && now < last - JITTER && gap() > JITTER) stuck.value = false;
    else if (now > last && gap() < NEAR) stuck.value = true;
    last = now;
    if (stuck.value && !byHand && gap() > JITTER) toEnd();
  }
  const onHand = () => (touched = performance.now());
  // 点在内容右边的滚动条上。松手的事件有的浏览器不给，再看鼠标动的时候还按着没有
  const onGrab = (e) => e.target === box.value && e.offsetX >= box.value.clientWidth && (dragging = true);
  const onMove = (e) => (dragging &&= e.buttons > 0);
  // 作者自己点开、收起一段：他在看这里，变高了也别往下拉
  const release = () => (stuck.value = false);

  const observer = new ResizeObserver(() => {
    if (stuck.value) toEnd();
    else if (gap() <= JITTER) stuck.value = true;
  });
  onMounted(() => {
    observer.observe(box.value);
    observer.observe(content.value);
    window.addEventListener("pointermove", onMove);
  });
  onBeforeUnmount(() => {
    observer.disconnect();
    window.removeEventListener("pointermove", onMove);
  });
  return { stuck, toEnd, release, onScroll, onHand, onGrab };
}
