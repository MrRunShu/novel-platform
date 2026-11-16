// 优先用异步剪贴板接口；它在非安全环境或被拒绝时不可用，退回到"选中一个临时文本框再复制"。成功返回 true。
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    /* 退回旧办法 */
  }
  const box = document.createElement("textarea");
  box.value = text;
  box.style.cssText = "position:fixed;opacity:0";
  document.body.append(box);
  box.select();
  try {
    return document.execCommand("copy");
  } catch {
    return false;
  } finally {
    box.remove();
  }
}
