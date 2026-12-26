import { ref, watch } from "vue";

const kept = new Map();

// 记在这台电脑浏览器里的小习惯（侧栏收没收、字号、读到哪），不是作品内容。读不出来就用 start。
// 同一个 key 到处拿到的是同一个 ref。
export function usePref(key, start) {
  if (kept.has(key)) return kept.get(key);
  const name = "novel:" + key;
  let saved = null;
  try {
    saved = JSON.parse(localStorage.getItem(name));
  } catch {
    // 存的东西坏了：当没存过
  }
  const value = ref(saved ?? start);
  watch(value, (now) => localStorage.setItem(name, JSON.stringify(now)));
  kept.set(key, value);
  return value;
}
