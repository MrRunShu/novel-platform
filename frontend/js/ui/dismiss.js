import { onBeforeUnmount, onMounted } from "vue";

// 弹层的两种收起办法：点到外面、按 Esc。root 是包住触发按钮和弹层的元素；isOpen 为假时什么都不做。
// Esc 只收这一层：拦住默认动作，不然外面的对话框（原生 dialog）会跟着一起关掉。输入法选字时的 Esc 是取消选字，不算。
export function useDismiss(root, isOpen, close) {
  const onDown = (e) => {
    if (isOpen() && root.value && !root.value.contains(e.target)) close();
  };
  const onKey = (e) => {
    if (e.key === "Escape" && !e.isComposing && isOpen()) {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  };
  onMounted(() => {
    document.addEventListener("pointerdown", onDown, true);
    document.addEventListener("keydown", onKey, true);
  });
  onBeforeUnmount(() => {
    document.removeEventListener("pointerdown", onDown, true);
    document.removeEventListener("keydown", onKey, true);
  });
}
