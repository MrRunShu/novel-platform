import { computed, shallowReactive, shallowRef, watch } from "vue";
import { isTip } from "../book/inbox.js";
import { peekDraft } from "../ui/drafts.js";

const CALM = 6000; // 毫秒：写要求的，停手这么久才算写完
const SOON = 1500; // 处理完最后一件，等一等：AI 照他的意见又开了工的，过会儿还有东西要他看
const TRIES = 5; // 后台说现在不合适，过会儿再试，最多这么多次

const REQUIREMENTS = "requirements";
const SETTINGS = "settings";
const DENIED = "settings:one";
const REVIEW = "review:";
const SLOW = [REQUIREMENTS, DENIED];
const WHY = { [REQUIREMENTS]: "requirements", [SETTINGS]: "settings", [DENIED]: "settings" };

// 待处理里，每一批各还剩几件等他定：一次审核是一批，待确认的新设定合起来是一批
function leftIn(inbox) {
  const left = new Map();
  const add = (key, n) => left.set(key, (left.get(key) || 0) + n);
  for (const x of inbox || []) {
    if (x.review && x.type !== "error" && !isTip(x)) add(REVIEW + x.review, 1);
    if (x.kind === "new") add(SETTINGS, (x.groups || []).reduce((n, g) => n + g.items.length, 0) || 1);
  }
  return left;
}

/**
 * 他在左边做完一件事、正等着 AI 接话的时候，请 AI 主动回一次。改了「我的要求」；处理完一次审核里等他定的；处理完一批待确认的设定；否掉了 AI 写的设定里的一项（同一件事 AI 常写在两处）。
 * 这里只管时机：攒成一次；他正在打字、AI 正在说话或干活时先等着；他先发了话就不另回。有没有可说的由后台定。
 * 返回 { requirementsChanged, settingDropped }：改了要求、动手去掉了设定里的东西，就调一次。只记在这个窗口里，刷新、重开不会补着回。
 */
export function openAnswerBack(book, chat) {
  const due = shallowReactive(new Map()); // 哪一批 → 试过几次
  const again = shallowRef(0);
  const left = computed(() => leftIn(book.inbox.data));
  const touch = (key) => (due.set(key, 0), again.value++);

  // 只认这个窗口里他自己动手的：AI 改掉的、别的窗口处理的，不归这里回
  watch(left, (now, was) => {
    if (!book.changing.value) return;
    for (const [key, n] of was) if ((now.get(key) || 0) < n) touch(key);
  }, { flush: "sync" });

  const isReady = (key) => !left.value.get(key);
  const next = computed(() => [...due.keys()].find(isReady) || "");
  // 他先发了话：能回的都随那句话带走了；审核还没处理完的，处理完再说
  watch(() => chat.state.spoken, () => [...due.keys()].filter(isReady).forEach((key) => due.delete(key)), { flush: "sync" });
  // 开书自己接着往下问、往下做，那就是接话了
  watch(() => book.working.value.some((job) => job.kind === "opening"), (now) => now && [SETTINGS, DENIED].forEach((key) => due.delete(key)));

  const typed = computed(() => {
    const { want = "", no = "", editing = "", text = "" } = peekDraft("world:requirements/both") || {};
    return [want, no, editing && text, peekDraft(`chat:${chat.state.id}/say`) || ""].map((x) => x.trim()).filter(Boolean).join("\n");
  });
  const busy = computed(() => !!typed.value || !!chat.state.reply || !!chat.state.question || chat.state.state !== "ready" || book.working.value.length > 0);

  let timer = 0;
  const wait = () => {
    clearTimeout(timer);
    if (next.value && !busy.value) timer = setTimeout(respond, SLOW.includes(next.value) ? CALM : SOON);
  };
  watch([next, busy, again], wait);

  async function respond() {
    const key = next.value;
    const tries = due.get(key) + 1;
    due.delete(key);
    try {
      await chat.respond(key.startsWith(REVIEW) ? { why: "review", review_id: key.slice(REVIEW.length) } : { why: WHY[key], review_id: "" });
    } catch (e) {
      // 409 是现在不合适。别的没回成：改动还是未读，随他下一句话带去
      if (e.status === 409 && tries < TRIES && !due.has(key)) (due.set(key, tries), again.value++);
    }
  }
  return { requirementsChanged: () => touch(REQUIREMENTS), settingDropped: () => touch(DENIED), close: () => clearTimeout(timer) };
}
