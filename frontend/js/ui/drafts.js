import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import { reasonOf } from "./useTask.js";

// 正在填、还没存上的字，全部的页共用。按「哪个东西的哪一格」（例：stage:z4/intro）留在内存里：
// 切走再回来还在，存成了或者点了取消才清；换了东西就是另一份，旧的字存不进新的里。
// 内置种类这类东西每本书的 id 都一样，所以键前面再带上是哪本书：换书时外面调一次 openDraftsOf(书的 id)。
const kept = reactive(new Map());
const book = ref("");
const full = (key) => `${book.value}|${key}`;
const changed = (draft) => JSON.stringify(draft.now) !== draft.from;

export const openDraftsOf = (bookId) => (book.value = bookId);
// 这本书里还有没存的吗。kinds 只问某几种东西（"card:"、"stage:"），不给就问全部
export const hasDrafts = (...kinds) =>
  [...kept].some(([key, draft]) => changed(draft) && (kinds.length ? kinds : [""]).some((kind) => key.startsWith(full(kind))));
export const peekDraft = (key) => kept.get(full(key))?.now; // 打到一半的内容；没有就是 undefined
export const isKept = (key) => kept.get(full(key))?.busy === false; // 正在存的不算：多半马上就清掉了
// 东西删掉以后，它身上没存的字也不要了。of 是引用（line:l1）
export const dropDrafts = (of) => [...kept.keys()].filter((key) => key.startsWith(full(of + "/"))).forEach((key) => kept.delete(key));

// 关页面、刷新时提醒，不管是哪本书的
globalThis.addEventListener?.("beforeunload", (e) => [...kept.values()].some(changed) && e.preventDefault());

/**
 * 一格（或一张表单）的草稿。key：() => 哪个东西的哪一格；start：() => 打开时框里的内容（文字，或装着几栏的对象）。
 * always：这张表单一出现就是打开的（不给就要自己 open，draft 为空表示没在改）。
 * draft：{ now 现在的内容, busy 正在存, error 没存上的原因 }，或 null。
 * save(做法)：做法收到 now、返回 Promise。成了就清掉；失败留着字，原因写进这一份自己的 error，
 * 所以存到一半换了别的东西，结果也不会落到别人头上。
 */
export function useDraft(key, start, always = false) {
  const at = () => full(key());
  const draft = computed(() => kept.get(at()) || null);
  let gone = false; // 存着存着表单已经收走了：清掉以后不要再开一份
  function open() {
    if (kept.has(at())) return;
    const now = start();
    kept.set(at(), { now, from: JSON.stringify(now), busy: false, error: "" });
  }
  function clear(which) {
    kept.delete(which);
    if (always && !gone && which === at()) open();
  }
  async function save(work) {
    const mine = at();
    const it = kept.get(mine);
    if (!it || it.busy) return false;
    Object.assign(it, { busy: true, error: "" });
    try {
      const made = (await work(it.now)) ?? true;
      if (kept.get(mine) === it) clear(mine);
      return made;
    } catch (e) {
      it.error = reasonOf(e);
      return false;
    } finally {
      it.busy = false;
    }
  }
  // 打开了没改过的不留
  const leave = (old) => kept.has(old) && !changed(kept.get(old)) && !kept.get(old).busy && kept.delete(old);
  watch(at, (now, old) => (leave(old), always && open()), { flush: "sync" });
  onBeforeUnmount(() => ((gone = true), leave(at())));
  if (always) open();
  return { draft, open, save, drop: () => clear(at()) };
}

// 一出现就开着、点「取消」就收掉的表单：form 是各栏现在的内容，cancel 不要这些字了并告诉外面收起来。
// onKey(e, 提交)：输入框里回车就提交，Esc 取消；输入法选字时的不算
export function useForm(key, start, emit) {
  const { draft, save, drop } = useDraft(key, start, true);
  const cancel = () => (drop(), emit("cancel"));
  function onKey(e, submit) {
    if (e.isComposing) return;
    if (e.key === "Enter" && e.target.tagName === "INPUT") (e.preventDefault(), submit());
    if (e.key === "Escape" && !draft.value.busy) cancel();
  }
  return { draft, save, form: computed(() => draft.value.now), cancel, onKey };
}
