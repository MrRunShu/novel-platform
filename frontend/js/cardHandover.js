import { ref } from "vue";
import { api, errorText } from "./api.js";
import { annotationsOf, draftsOf, isBodyNote, promoteDrafts, sendIdeaDraft, takeIdeaDraft } from "./annotations.js";
import { CHAPTER_STATUS } from "./chapterInfo.js";
import { changeRow } from "./chatSession.js";
import { LABELS } from "./labels.js";
import { watchPlanRetry } from "./planProgress.js";
import { markSending, removeNote } from "./stores/chat.js";

// 已有的故事卡页上"交给 AI"做的事：按批注改、让 AI 规划章表、连续写章，状态行和结果都混进聊天的消息流。
// chat 是 useChatSession 的返回（用它的 add / remove）；where() 返回 {novelId, scope}；handlers.changed() 内容被改了；
// handlers.writeAll()：发现还有没写完的章时调，由页面开始连续写章（见 assign）。
// handlers.rewriteChapters(notes)：批注里有"正文类"（chapter_body）时调，由页面确认后让 AI 一章章重写（见 assign）。
export function useCardHandover(chat, where, handlers) {
  const busy = ref(false); // 正在等规划或按批注改（几十秒）：输入区由调用方按它锁住
  const assigning = ref(false); // "交给 AI"正在查这张卡的章，决定做什么
  let epoch = 0; // 换了对话后，旧请求的结果不能再写进来

  // 换了对话（页面、书）后调：丢掉上一个对话的状态，旧请求的结果也不再采用
  function reset() {
    busy.value = false;
    assigning.value = false;
    epoch++;
  }

  function failed(text, again) {
    const row = chat.add({ kind: "error", text });
    row.onRetry = () => (chat.remove(row), again());
  }

  // 等一件要几十秒的事（规划章表、按批注改）：放等待气泡（chatSession 的 waiting）、锁住输入；
  // 成功了 done(结果) 放回结果并让页面刷新；失败放一行带"重试"的错误。
  async function waiting(wait, call, done, again) {
    const mine = epoch;
    busy.value = true;
    const status = chat.add({ kind: "ai", text: "", streaming: true, wait });
    try {
      const result = await call(status);
      if (mine !== epoch) return;
      chat.remove(status);
      done(result);
      handlers.changed();
      return true;
    } catch (e) {
      if (mine !== epoch) return;
      chat.remove(status);
      failed(errorText(e), again);
    } finally {
      if (mine === epoch) busy.value = false;
    }
  }

  // ---- 已有的故事卡：让 AI 规划章表 ----
  // 只在卡上一章都没有时调（见 assign）
  const planCard = (base) =>
    waiting(
      LABELS.planning,
      async (status) => {
        const stop = watchPlanRetry(base, (n) => (status.wait = n ? LABELS.planRetry(n) : LABELS.planning));
        try {
          return await api("POST", `${base}/plan/generate`);
        } finally {
          stop();
        }
      },
      (done) => chat.add({ kind: "ai", text: `规划了 ${done.chapters} 章。建议卡就在下面，看一眼没问题点“${LABELS.suggest.accept}”；想细改章表，再进聚焦模式。` }),
      () => planCard(base),
    );

  // 按批注改：把输入框上方的批注条交给 AI，改好后聊天里出"已改：…（撤销）"一行，撤销走计划格子自己的接口。
  // 成功才清掉批注条；失败留着，可以重试。成功返回 true
  // then：成功后接着做的事（重试成功也会做）
  // 发送期间批注条标成 sending（输入框上方不显示），失败了再放回去
  async function sendNotes(base, notes, then) {
    const ids = notes.map((n) => n.id);
    markSending(ids, true);
    const ok = await waiting(
      LABELS.anno.applying,
      () => api("POST", `${base}/annotations/apply`, { notes: notes.map(({ target, label, text }) => ({ target, label, text })) }),
      (done) => {
        notes.forEach((n) => removeNote(n.id));
        chat.add(changeRow(LABELS.anno.applied, done.summary, done.change_id, `${base}/annotations/undo/${encodeURIComponent(done.change_id)}`));
        then?.();
      },
      () => sendNotes(base, notes, then),
    );
    if (!ok) markSending(ids, false);
    return ok;
  }
  // 先在聊天里放一行"用户"消息，让人看到发出去了什么；重试走 sendNotes，不再放第二行
  function applyNotes(base, notes, then) {
    chat.add({ kind: "user", text: "", notes: notes.map(({ label, text }) => ({ label, text })) });
    return sendNotes(base, notes, then);
  }

  // 已有的故事卡页上，"交给 AI"只有一个意思，按这张卡现在的样子分派：
  // 先把"保存"过的草稿转成批注条。有批注条：按批注改（计划类先应用；正文类 chapter_body 后端不认，交给页面确认后重写）→ 一章都没有：规划 → 还有没写完的章：连续写（页面做）→ 都写完了：说一句话
  // "我的想法"框里保存、还没发的想法一起发给 AI：一开始取走（点两下不会发两次），等下面的动作做完再作为作者的一句话发（和聊天输入框同一条路，这时才不会和计划、批注应用抢着用对话）
  async function assign(base) {
    if (busy.value || assigning.value) return;
    const { novelId, scope } = where();
    const idea = takeIdeaDraft(scope);
    try {
      return await assignNow(base);
    } finally {
      if (idea) sendIdeaDraft(novelId, scope, idea);
    }
  }
  async function assignNow(base) {
    const mine = epoch;
    const { scope } = where();
    // "保存"过的批注草稿和批注条一起交给 AI。要先确认章还在：改正文批注的那一章被删了，草稿就丢掉
    let chapterIds = null;
    if (draftsOf(scope).some((d) => d.meta.target?.chapter_id)) {
      assigning.value = true;
      try {
        chapterIds = new Set((await api("GET", `${base}/chapters`)).map((c) => c.id));
      } catch (e) {
        if (mine === epoch) failed(errorText(e), () => assign(base));
        return;
      } finally {
        assigning.value = false;
      }
      if (mine !== epoch) return;
    }
    promoteDrafts(scope, chapterIds);
    const notes = annotationsOf(scope);
    if (notes.length) {
      const body = notes.filter(isBodyNote);
      const plan = notes.filter((n) => !isBodyNote(n));
      const rewrite = body.length ? () => handlers.rewriteChapters(body) : null;
      // 计划类应用成功（包括失败后用户点"重试"成功）才接着重写
      if (plan.length) return applyNotes(base, plan, rewrite);
      return rewrite?.();
    }
    assigning.value = true;
    try {
      const have = await api("GET", `${base}/chapters`);
      if (mine !== epoch) return;
      if (!have.length) return await planCard(base);
      if (have.some((c) => c.status !== CHAPTER_STATUS.DONE)) return handlers.writeAll();
      chat.add({ kind: "ai", text: LABELS.run.allDone });
    } catch (e) {
      if (mine === epoch) failed(errorText(e), () => assign(base));
    } finally {
      assigning.value = false;
    }
  }

  return { busy, assigning, reset, assign };
}
