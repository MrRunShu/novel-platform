import { computed, ref, shallowRef } from "vue";
import { api, errorText } from "./api.js";
import { annotationsOf, draftsOf, isBodyNote, promoteDrafts, sendIdeaDraft, takeIdeaDraft } from "./annotations.js";
import { draftKey, dropDraft } from "./cardDrafts.js";
import { CHAPTER_STATUS } from "./chapterInfo.js";
import { changeRow, placedBeatsRow } from "./chatSession.js";
import { LABELS } from "./labels.js";
import { watchPlanRetry } from "./planProgress.js";
import { takePendingIdea } from "./pendingIdea.js";
import { readStored, writeStored } from "./storage.js";
import { markSending, refreshSuggestions, removeNote } from "./stores/chat.js";

const AUTO_KEY = "novel-platform.flow.auto.";
// 记住"这个对话（书 + scope）已经自动开始过流程"：用户中途放弃后，刷新页面不该又被拉起来。
// 世界观和每一卷各记各的，所以 key 要带 scope。localStorage 不可用时只靠本次页面生命周期内的 Set
const attempted = new Set();
const remembered = (key) => !!readStored(AUTO_KEY + key);
const remember = (key) => writeStored(AUTO_KEY + key, "1");

// 一条补完流程（flows 接口）在对话里的样子：暂停卡、走完的确认卡、出错行，都混进 chat 的消息流。
// chat 是 useChatSession 的返回（用它的 add / remove / waitingOnCard）；where() 返回 {novelId, scope, volumeName, steps 页面的站清单}；handlers.changed() 内容可能被改了；
// handlers.done(res) 流程走完（res 带 results 和 next），调用方要换页面时用；
// handlers.go(路由) 采纳了卷纲放出的点子卡后进它的卡页；
// handlers.afterCore() 可选，补完第 1 站（core）写完、第 2 站的问题卡出现之前先做的事（挑卖点和书名）；只在世界观对话里给。
// 后端停着问题卡而页面上没显示它时（折起来了、重新打开页面），resumeTitle 是那一站的名字，页面据此放常驻入口，点它调 resume()。
// handlers.beforeAutoStart() 可选，自动开始前先放一张卡等用户处理完（只在真的要自动开始时调，刷新后被记录挡掉的不调）。
// handlers.writeAll()：已有的故事卡页上"交给 AI"发现还有没写完的章时调，由页面开始连续写章（见 assign）。
// handlers.rewriteChapters(notes)：批注里有"正文类"（chapter_body）时调，由页面确认后让 AI 一章章重写（见 assign）。
// 流程是同步 HTTP（调模型要几十秒）：请求期间对话里放一行"AI 正在写"（note.live，画成细行），输入区由调用方按 busy 锁住。
// 问题卡一出现这一行就撤了：等回答时卡本身就是当前一站。
export function useFlowSession(chat, where, handlers) {
  const busy = ref(false);
  const assigning = ref(false); // "交给 AI"正在查这张卡的章，决定做什么
  const paused = ref(null); // 后端停在哪：{kind:'question'|'error', mustAsk, title}；null 是没有进行中的流程
  const waitingIdea = ref(null); // "AI 带我走"在等用户说一句：存着要做的任务队列
  const current = shallowRef(null); // 页面上代表这次暂停的那一行：问题卡或出错行
  let askOffer = null; // "现在补吗"那张确认卡；页面上的东西已经有了（比如采纳了卷纲）它就过时了（见 dropAskOffer）
  let epoch = 0; // 换了对话后，旧请求的结果不能再写进来
  let prefill = ""; // 自动开始时带来的想法：放进接下来出现的第一张问题卡，只用一次
  const afterCoreRunning = ref(false); // 等 afterCore（挑卖点和书名）期间：第 2 站的卡还没放出，别让第二次 show 或 take 再放一张
  let queuedTake = null; // afterCore 期间聊天 agent 替作者答了题、流程又往下走：新的卡先存着，afterCore 结束再放（不能丢）
  let shownTask = ""; // 上一张放进聊天的问题卡是哪一站：补完是一次队列跑到底，第 1 站写盘后直接给出第 2 站的卡，靠它认出"刚走完第 1 站"

  const url = (tail, withScope = false) => {
    const { novelId, scope } = where();
    return `/novels/${encodeURIComponent(novelId)}/flows/${tail}` + (withScope ? `?scope=${encodeURIComponent(scope)}` : "");
  };

  const showing = () => !!current.value && (current.value.kind === "error" || current.value.reply === null);
  const resumeTitle = computed(() => (paused.value && !showing() && !busy.value && !afterCoreRunning.value ? paused.value.title : ""));
  const pausedAt = (res) => (res.pending ? { kind: res.kind, mustAsk: res.must_ask, title: res.title } : null);

  // again 缺省时不给"重试"：答题被拒绝后问题卡会重新展开，用户直接再答一次就是重试
  function failed(text, again, discard) {
    const row = chat.add({ kind: "error", text });
    if (again) row.onRetry = () => (chat.remove(row), again());
    if (discard) row.onDiscard = () => (chat.remove(row), discard());
    return row;
  }

  // 第几站按页面的站清单数，不按这次要补的队列数（只补第 2 站时队列里它排第一）
  const stationNo = (task, inQueue) => where().steps.findIndex((s) => s.id === task) + 1 || inQueue + 1;

  async function show(res) {
    if (afterCoreRunning.value) return;
    paused.value = pausedAt(res);
    current.value = null;
    if (res.pending && res.kind === "error") {
      current.value = failed(res.message, () => reply({ action: "retry" }), () => reply({ action: "discard" }));
    } else if (res.pending) {
      if (shownTask === "core" && res.task !== "core" && res.index > 0 && handlers.afterCore) {
        const mine = epoch;
        shownTask = res.task;
        afterCoreRunning.value = true;
        try {
          await handlers.afterCore();
        } catch {
          // 挑卖点和书名只是顺带的一步，出错就跳过，继续放第 2 站的卡，别让流程卡死在后端的暂停点
        } finally {
          if (mine === epoch) afterCoreRunning.value = false; // 换过对话后 reset 已经清了，旧的等待不能动新的
        }
        if (mine !== epoch) return;
        if (queuedTake) {
          // 等的这段时间里流程已经往下走了，手里这张卡过时了：改放排队的那张
          const latest = queuedTake;
          queuedTake = null;
          await show(latest);
          handlers.changed();
          return;
        }
      }
      shownTask = res.task;
      const next = res.tasks[res.index + 1];
      const station = { task: res.task, round: res.round, no: stationNo(res.task, res.index), title: res.title, next: next?.title, nextNo: next && stationNo(next.id, res.index + 1) };
      const { novelId, scope } = where();
      const key = draftKey([novelId, scope, res.task, res.round], res.card);
      current.value = chat.add({ kind: "card", reply: null, payload: { type: "question", source: "flow", card: res.card, station, prefill, draftKey: key } });
      prefill = "";
    } else if (res.done) {
      refreshSuggestions(); // 补完可能提了待确认的能力与规则修改、人物页的资源和状态
      const placed = res.discarded ? [] : res.results.map(placedRow);
      if (res.next) {
        const confirm = chat.add({ kind: "card", reply: null, payload: { type: "confirm", source: "flow", ...res.next, ...adoptPick(res.next.primary) } }); // 新建卡走完没有下一步卡
        // 撤销了放出的点子卡，"先写哪一张"就没有意义了：折成"没回答"
        const batch = placed.find((row) => row?.undoCall);
        if (batch) {
          const undoCall = batch.undoCall;
          batch.undoCall = async () => (await undoCall(), (confirm.expired = true));
        }
      }
      handlers.done?.(res);
    }
  }

  // 卷纲落笔后的两行（画布）：已改卷纲、已新增 N 个建议节拍（撤销就是把这批节拍都拒绝掉）
  const volumeOf = () => where().scope.slice("volume:".length);
  function placedRow(result) {
    const R = LABELS.outlineRows;
    if (result.beat_ids) return chat.add(placedBeatsRow(where().novelId, result.beat_ids));
    if (result.ref?.startsWith("outline:")) {
      const { volumeName } = where();
      return chat.add(changeRow(R.changed, volumeName ? R.outline(volumeName) : "卷纲", result.change_id));
    }
  }

  // "写「卡名」"：先采纳这张点子卡（此时才规划，要等一会），成功了再进它的卡页，停在卡页不自动写
  function adoptPick(primary) {
    if (primary.action !== "adopt_card") return {};
    return { onPick: (which) => which === "primary" && adoptIdea(primary.target) };
  }
  function adoptIdea(target) {
    const cardId = target.split("/").pop();
    const { novelId } = where();
    const path = `/novels/${encodeURIComponent(novelId)}/volumes/${encodeURIComponent(volumeOf())}/cards/${encodeURIComponent(cardId)}/accept`;
    return waiting(LABELS.planning, () => api("POST", path), () => handlers.go?.(target.replace(/^#/, "")), () => adoptIdea(target));
  }

  // 成功返回 true
  // station：已知这次在写哪一站时给 {no, title}，细行上会带站号和站名
  async function run(label, call, onRejected, station) {
    const mine = epoch;
    busy.value = true;
    const status = chat.add({ kind: "note", live: true, station, text: station ? `${label} ${station.title}` : label });
    try {
      const res = await call();
      if (mine !== epoch) return false;
      chat.remove(status);
      show(res);
      handlers.changed();
      return true;
    } catch (e) {
      if (mine !== epoch) return false;
      chat.remove(status);
      if (await onRejected?.(e)) return false; // 调用方自己处理完了（过时的卡换成了现在的）
      failed(errorText(e), onRejected ? null : () => run(label, call, onRejected, station));
      return false;
    } finally {
      if (mine === epoch) busy.value = false;
    }
  }

  const reply = (action, onRejected, station) =>
    run("AI 正在写", () => api("POST", url("reply", true), action), onRejected, station);

  function start(queue, idea = "") {
    waitingIdea.value = null;
    return run("AI 正在准备第一个问题", () => api("POST", url("start"), { scope: where().scope, queue, idea }));
  }

  // 换了对话（页面、书）后调：丢掉上一个对话的流程状态，旧请求的结果也不再采用。返回新的 epoch
  function reset() {
    busy.value = false;
    assigning.value = false;
    paused.value = null;
    waitingIdea.value = null;
    current.value = null;
    shownTask = "";
    afterCoreRunning.value = false; // 那张等着的候选卡已经随对话清掉，不会再有人答它
    queuedTake = null;
    askOffer = null;
    return ++epoch;
  }

  // 新书第一次进世界观页、新故事卡页等：自动开始一次。有进行中的流程时不会调到这里。返回有没有真的开始（被记录挡掉返回 false）。
  // visit 有值时是"每次进入都开始一次"（新故事卡页）：只在本次进入内防重复，不记进 localStorage，下次进入照常开始。
  async function autoStart(queue, visit = "") {
    const { novelId, scope } = where();
    const key = visit ? `${novelId}:${scope}:${visit}` : `${novelId}:${scope}`;
    if (paused.value || attempted.has(key) || (!visit && remembered(key))) return false;
    attempted.add(key);
    const mine = epoch;
    await handlers.beforeAutoStart?.();
    if (mine !== epoch) return true;
    if ((await start(queue)) && !visit) remember(key);
    return true;
  }

  // 一句话加一张确认卡：主按钮做 onYes，次按钮"先不用"什么都不做。卡只是个建议，不锁输入框（和走完的确认卡一样）
  function offerCard(text, label, onYes) {
    return chat.add({
      kind: "card",
      reply: null,
      payload: {
        type: "confirm",
        source: "flow",
        text,
        primary: { label, action: "local" },
        secondary: { label: "先不用", action: "local" },
        onPick: (which) => which === "primary" && onYes(),
      },
    });
  }

  const fetchPending = () => api("GET", url("pending", true));

  // 聊天一打开，按"这个页面对应的东西现在是什么情况"决定放什么（每次打开只调一次；关掉聊天就清空，所以"先不用"不用另外记）。
  // opening：{auto 要不要自动开始, queue 要做的任务, visit, offer: {ask:{text,label}, resume:true|null}|null}。
  //   后端停着的流程：auto 或没有 offer.resume 时直接还原；否则只记下停在哪（常驻入口问"继续吗"）。
  //   没有停着的：auto 就自动开始；没开始（没要求或被记录挡掉）且有 offer 就问"现在补吗"（聊天里停着一张卡时不问，免得两件事抢着问）。
  async function open({ auto = false, queue = [], visit = "", offer = null }) {
    const mine = epoch;
    // 点台词带来的想法只在第 1 站第一张问题卡（自动开始的或恢复出的）上用；不管用没用上，每次打开都在这里清掉
    const idea = takePendingIdea(where().novelId);
    let res;
    try {
      res = await fetchPending();
    } catch (e) {
      if (mine === epoch) failed(errorText(e), () => open({ auto, queue, visit, offer }));
      return;
    }
    if (mine !== epoch) return;
    if (res.pending) {
      if (auto || !offer?.resume) {
        // 恢复出来的第 1 站问题卡同样带入想法；别的站、别的情况丢弃
        if (res.kind === "question" && res.task === "core" && res.index === 0) prefill = idea;
        show(res);
        prefill = "";
      } else paused.value = pausedAt(res);
      return;
    }
    if (auto) {
      prefill = idea;
      const started = await autoStart(queue, visit);
      prefill = "";
      if (started) return;
    }
    if (mine === epoch && offer && !chat.waitingOnCard()) askOffer = offerCard(offer.ask.text, offer.ask.label, () => start(queue));
  }

  // 页面不再要这句提问了（要补的东西已经有了）：把还摆着的"现在补吗"收起来
  function dropAskOffer() {
    if (askOffer) chat.remove(askOffer);
    askOffer = null;
  }

  // 常驻入口点"继续"：问后端现在停在哪张卡（可能已经不是离开时那张）
  let resuming = false;
  async function resume() {
    if (resuming) return;
    resuming = true;
    const mine = epoch;
    try {
      const res = await fetchPending();
      if (mine === epoch && !showing()) await show(res);
    } catch (e) {
      if (mine === epoch) chat.add({ kind: "note", text: errorText(e) });
    } finally {
      resuming = false;
    }
  }

  // AI 或确认卡请页面开始补某一站。steps 是页面的站清单 [{id, done}]；step 空串就从第一个没补的开始
  async function startStation(step, steps) {
    const mine = epoch;
    dropAskOffer();
    const named = steps.findIndex((s) => s.id === step);
    const at = named >= 0 ? named : steps.findIndex((s) => !s.done);
    let res;
    try {
      res = await fetchPending();
    } catch (e) {
      if (mine === epoch) failed(errorText(e), () => startStation(step, steps));
      return;
    }
    if (mine !== epoch) return;
    if (res.pending) {
      // 后端一次只能停着一个流程：先把停着的那张拿出来
      if (named >= 0 && res.task !== step) chat.add({ kind: "note", text: "有一次补完正在进行，先处理它" });
      if (!showing()) await show(res);
    } else if (at >= 0) {
      await start([steps[at].id, ...steps.slice(at + 1).filter((s) => !s.done).map((s) => s.id)]);
    }
  }

  // ---- 对话里的卡 ----
  function answer(card, value) {
    card.reply = value;
    // 确认卡不是流程的问题：没有 onPick 的（走完后的"下一步"）点完不用告诉后端
    if (card.payload.onPick || card.payload.type === "confirm") return card.payload.onPick?.(value);
    const action = value.skip ? { action: "skip" } : { action: "answer", answers: value.answers };
    return replyToCard(card, action);
  }

  function replyToCard(card, action, station) {
    const call = async () => {
      const res = await api("POST", url("reply", true), { ...action, ...which(card) });
      dropDraft(card.payload.draftKey);
      return res;
    };
    return run("AI 正在写", call, (e) => refused(card, e), station);
  }

  // 回答被拒绝：卡重新展开让作者再答。要是它过时了（流程已经往下走、出错停住或结束了），换成现在的样子，返回 true
  async function refused(card, e) {
    card.reply = null;
    if (e.status !== 400) return false;
    const mine = epoch;
    const now = await fetchPending().catch(() => null);
    if (!now || mine !== epoch) return false;
    const { task, round } = card.payload.station;
    if (now.pending && now.kind === "question" && now.task === task && now.round === round) return false;
    chat.remove(card);
    chat.add({ kind: "note", text: LABELS.resume.stale });
    await show(now);
    handlers.changed();
    return true;
  }

  // 回的是第几站、第几轮：和后端现在停着的对不上会被拒绝
  const which = (card) => ({ task: card.payload.station.task, round: card.payload.station.round });
  // 页面上现在有没有显示着没回答的补完问题卡
  const cardShowing = () => current.value?.kind === "card" && current.value.reply === null;

  // 用户没回答、直接在输入框说话：问题卡折起来（不是回答，流程仍停在原处），常驻入口随之出现
  function fold() {
    if (!cardShowing()) return;
    current.value.reply = { folded: true };
    current.value = null;
  }

  // 聊天 agent 替作者答了问题卡：流程已往下走，像点完卡上的"我来填"那样展示下一步
  function take(res) {
    if (afterCoreRunning.value) {
      queuedTake = res;
      return;
    }
    show(res);
    handlers.changed();
  }

  // 等一件要几十秒的事（规划章表、按批注改、采纳点子卡）：放等待气泡（chatSession 的 waiting）、锁住输入；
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

  // ---- "交给 AI"三项 ----
  function walk(queue) {
    if (paused.value) return chat.add({ kind: "note", text: "有一次补完正在进行，先处理它" });
    if (!queue.length || waitingIdea.value) return;
    chat.add({ kind: "ai", text: "有什么想跟我说的吗？" });
    waitingIdea.value = queue;
  }
  const restable = computed(() => cardShowing() && paused.value?.kind === "question" && !paused.value.mustAsk);
  function rest() {
    if (!restable.value) return;
    const card = current.value;
    card.reply = { rest: true };
    // 交给 AI 之后写的一定是下一站
    const { station } = card.payload;
    const next = station?.next ? { no: station.nextNo, title: station.next } : undefined;
    return replyToCard(card, { action: "rest_auto" }, next);
  }
  function self() {
    waitingIdea.value = null;
  }
  // 等着的那一句话发出去：成为流程的 idea，不走聊天 agent
  function sendIdea(text) {
    if (text) chat.add({ kind: "user", text });
    return start(waitingIdea.value, text);
  }

  return { busy, assigning, paused, waitingIdea, resumeTitle, restable, cardShowing, reset, open, resume, startStation, dropAskOffer, fold, take, answer, walk, rest, self, sendIdea, assign };
}
