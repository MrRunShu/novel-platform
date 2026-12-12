import { ref, reactive, watch } from "vue";
import { ApiError, api, errorText } from "./api.js";
import { draftKey, dropDraft } from "./cardDrafts.js";
import { liveCards } from "./flowRows.js";
import { CHAT_SESSIONS, LABELS, LINES } from "./labels.js";
import { NO_ROUTE_TEXT } from "./navigation.js";
import { cardRoute, hideRefs, linesPath, worldRoute, writeRoute } from "./nodes.js";
import { refreshSuggestions } from "./stores/chat.js";
import { loadNovels } from "./stores/novel.js";
import { streamPost } from "./stream.js";

// 一个对话（一个 session）的全部状态和动作：还原历史、发送、回答卡、撤销、停止。
// 回复在后端跑完，页面只是读它：还原时发现还在回复（busy），就显示"正在回复"和停止按钮，隔一会儿重取历史直到完成。
// where() 返回当前 {novelId, scope, sessionId}：sessionId 是对话本身（属于书，换页面不变），scope 是作者此刻在哪个页面（随页面变，每次发话都带给后端，决定 AI 有哪些工具）；
// 没有 sessionId（还没建对话）时没有历史可还原，也不能发；handlers：changed() 内容被改了，go(path) 要换页面（返回 {ok, here}，见 navigation.js），
// cardCreated(data) 聊天在新故事卡页建出了卡（这轮回复读完才调，页面换到新卡页后历史里就是完整的）；
// station(站名) AI 把作者带去世界观页接着聊某一站。
// 开书的固定步骤：flow 是最近一次 step 事件的内容（加上审稿时的 docs 和 preview：卷页主线的稿给建议卡和线页面画节点的结构，别的是 null），不是消息；页面刷新后由页面从总览补上，见 ChatPanel。
// 固定流程起草的每一版稿是消息（flow_draft）：live 是"流程现在停着等作者存的就是这一版"，同一范围出了新版或流程往下走了就变假；
// saved 是"作者点存下（采纳）存的就是这一版"。
// 消息的 kind：user、ai、draft（专门起草的一稿，还没写进库）、flow_draft（固定流程的一版稿）、thought（回复前想过的，默认折叠）、change（已改/已新建，可撤销）、note、error、card。"交给 AI"（cardHandover）也往这里加消息。
// "已改 / 已新建"那一行（带撤销）：聊天事件和页面（写完一章）放进来的都是这个形状
// undoPath：撤销走哪个接口；不给就是通用的 /undo/<change_id>（按批注改的计划格子有自己的撤销，见 cardHandover 的 applyNotes）；
// 行上有 undoCall（异步函数）时撤销就是调它（卷纲放出的一批建议节拍、几个节拍合成的建议卡）
export const changeRow = (verb, what, changeId, undoPath = "") => ({ kind: "change", verb, what, changeId, undoPath, state: "applied", busy: false, reason: "" });

// 卷纲落笔后放出的一批建议节拍："已新增 N 个建议节拍"一行；撤销就是把这批节拍都拒绝掉，走拒绝待确认对象的同一个接口（/pending）。
// 聊天里改卷纲和"采纳卷纲建议"（suggestionSession）共用
export function placedBeatsRow(novelId, beatIds) {
  const R = LABELS.outlineRows;
  const row = changeRow(R.added, R.beats(beatIds.length), "");
  row.undoCall = async () => {
    let failure = null; // 其中已经采纳的节拍会被拒绝接口挡下：别的照常撤销，最后把原因说出来
    for (const id of beatIds) await api("POST", `/novels/${encodeURIComponent(novelId)}/pending/${encodeURIComponent(id)}/reject`).catch((e) => (failure ??= e));
    if (failure) throw failure;
  };
  return row;
}

// 几个节拍合成了一张建议卡："已改：第 N–M 个节拍合成建议卡「标题」，…"；撤销就是拒绝这张建议卡（节拍随之回到"还没合成卡"）
export function composedCardRow(novelId, volume, cardId, text) {
  const row = changeRow(LABELS.outlineRows.changed, text, "");
  row.undoCall = async () => {
    await api("POST", `/novels/${encodeURIComponent(novelId)}/volumes/${encodeURIComponent(volume)}/cards/${encodeURIComponent(cardId)}/reject`);
    refreshSuggestions();
  };
  return row;
}

// 这张卡名下模型提的线记录、资源变化、新线候选还在等确认：聊天里一行，点它去线库确认；三个数都是 0 就没有这一行。
// 数目由 GET …/cards/<卡>/proposals 现算（见 suggestionSession），这是生成这一行的唯一一处
export function proposedRow(proposed, novelId) {
  if (!proposed || !(proposed.records || proposed.resources || proposed.lines)) return null;
  return { kind: "note", text: LINES.proposed(proposed.records, proposed.resources, proposed.lines), to: linesPath(novelId) };
}

const CREATED_KIND = { doc: "设定", faction: "派系", person: "人物" };
const createdWhat = (d) => {
  if (d.kind === "category") return `类别「${d.category}」`;
  return CREATED_KIND[d.kind] ? `${CREATED_KIND[d.kind]}「${d.name}」` : "一个节点";
};

// AI 调用工具期间气泡里的字，按工具名；不显示 id/ref。没列到的统一"正在处理…"
export const THINKING = "AI 正在想";
const POLL_MS = 1500;
const WORKING = {
  read_content: "正在读取…",
  edit_content: "正在修改…",
  create_node: "正在新建…",
  plan_card_chapters: "正在规划章节…",
  read_abilities: "正在读取…",
  find_skills: "正在查技巧…",
  read_skill: "正在查技巧…",
  list_skills: "正在查技巧…",
  propose_abilities: "正在整理建议…",
  propose_lines: "正在整理线…",
  propose_directions: "正在想方向…",
  propose_beats: "正在提节拍…",
  start_write_chapter: "正在准备写章…",
  start_worldbuild: "正在打开世界观…",
  create_card: "正在建卡、拆章…",
  set_volume_notes: "正在修改…",
  edit_beats: "正在修改…",
  draft_content: "正在起草…",
  save_draft: "正在写入…",
};
const workingText = (tool) => WORKING[tool] ?? "正在处理…";

export function useChatSession(where, handlers) {
  const messages = ref([]);
  const busy = ref(false);
  const stopping = ref(false); // 点了停止，但有个工具正在做事，做完才停
  watch(busy, (replying) => replying || (stopping.value = false));
  const flow = ref(null); // 开书现在停在哪一步：{step_id, title, index, total, phase, question, can_revise, docs, preview, next?}；没收到过 step 事件是 null
  const summarized = ref(false); // 较早的对话是否已经压缩成摘要
  let epoch = 0; // 换了对话后，旧请求的结果不能再写进来
  let seq = 0;

  const base = () => {
    const { novelId, sessionId } = where();
    return `/novels/${encodeURIComponent(novelId)}/chat/${encodeURIComponent(sessionId)}`;
  };
  // 取历史带上页面范围：这一页的流程正停在看稿、对话里却没有这一版时（新对话），后端补上它
  const historyPath = () => `${base()}?scope=${encodeURIComponent(where().scope)}`;
  const make = (message) => reactive({ id: ++seq, ...message });
  const add = (message) => {
    const made = make(message);
    messages.value.push(made);
    return made;
  };

  const remove = (row) => {
    messages.value = messages.value.filter((m) => m !== row);
  };

  // undoable 为假：这次改动现在撤不了（撤过了、又被改过、服务重启过），不给撤销按钮
  const fixedUnless = (d, row) => (d.undoable === false ? { ...row, state: "fixed" } : row);
  const rowOf = {
    changed: (d) => fixedUnless(d, changeRow("已改", hideRefs(d.summary), d.change_id)),
    node_created: (d) => fixedUnless(d, changeRow("已新建", createdWhat(d), d.change_id)),
    book_changed: (d) => ({ ...changeRow(d.verb, d.what, ""), state: "fixed" }), // 书名题材、聊完的站：没有撤销
    beats_placed: (d) => fixedUnless(d, placedBeatsRow(where().novelId, d.beat_ids)),
    // 聊天里 AI 直接改了这一卷的节拍：撤销走节拍表自己的接口（整批还原）
    beats_edited: (d) => fixedUnless(d, changeRow(LABELS.outlineRows.changed, LABELS.outlineRows.beatsEdited(hideRefs(d.summary)), d.change_id, `/novels/${encodeURIComponent(where().novelId)}/beats/undo/${encodeURIComponent(d.change_id)}`)),
    // to：点这一行进那张卡。建卡途中刷新、离开过的作者只剩这一行能找到它
    card_created: (d) => fixedUnless(d, { ...changeRow("已新建", `故事卡「${d.title}」${d.note ? `。${d.note}` : ""}`, d.change_id), to: cardRoute(where().novelId, d.volume, d.card_id) }),
  };
  // AI 查过技巧：一行小字，只写技巧名，不放原文；不是内容改动，所以不触发页面重取
  const skillNote = (d) => ({ kind: "note", quiet: true, text: CHAT_SESSIONS.skillRead(d.names) });
  const draftRow = (d) => ({ kind: "draft", title: d.title, text: d.text });
  const flowDraftRow = (d) => ({ kind: "flow_draft", scope: d.scope, task: d.task, title: d.title, version: d.version, docs: d.docs, preview: d.preview ?? null, live: d.live !== false, saved: !!d.saved });
  // 这个范围的稿都不再等作者了；saving 为真（这一轮是点了存下）时，刚才还在等的那一版就是存下的那一版
  const unliveDrafts = (scope, saving = false) =>
    messages.value.forEach((m) => {
      if (m.kind !== "flow_draft" || m.scope !== scope) return;
      if (m.live) m.saved = saving;
      m.live = false;
    });
  // 回复前想过的、或没想成：两种历史事件各一行
  const thinkRows = {
    thought: (d) => ({ kind: "thought", title: CHAT_SESSIONS.thought(d.skills), text: d.text }),
    think_failed: (d) => ({ kind: "note", quiet: true, text: CHAT_SESSIONS.thinkFailed(d.reason) }),
  };
  const cardOf = (payload) => {
    const { novelId, sessionId } = where();
    const key = payload.type === "question" ? { draftKey: draftKey([novelId, sessionId], payload.card) } : {};
    return { kind: "card", payload: { ...payload, ...key }, reply: null };
  };
  const stoppedNote = () => ({ kind: "note", quiet: true, text: "已停止" });
  // 流程停在出错（报错本身不进记忆，后端按流程现状补的这一项）：和当场看到的一样是红色报错行，「重试」带 retry 重发作者最后一句话
  const flowErrorRow = (d) => ({
    kind: "error",
    text: d.message,
    retryable: true,
    request: { retryable: true, path: base(), body: { page_scope: d.scope, new_card_page: false, text: d.retry_text || CHAT_SESSIONS.retrySaid, retry: true } },
  });
  // 问题卡的每条回答自带问题原文（"问题：答案"），有回答时不再另写一遍问题
  const askedNote = (d) => ({ kind: "note", quiet: true, text: d.answers.join("；") || [d.text || d.questions.join("；"), d.label].join(" → ") });

  function fromHistory(m) {
    if (m.role === "user") return { kind: "user", uuid: m.uuid, rewindable: m.rewindable, text: m.text, quote: m.quote, modifier: m.modifier, passed: m.passed };
    if (m.role === "assistant") return { kind: "ai", uuid: m.uuid, text: m.text };
    if (m.event === "skill_read") return skillNote(m.data);
    if (m.event in thinkRows) return thinkRows[m.event](m.data);
    if (m.event === "draft") return draftRow(m.data);
    if (m.event === "flow_draft") return flowDraftRow(m.data);
    if (m.event === "stopped") return stoppedNote();
    if (m.event === "flow_error") return flowErrorRow(m.data);
    // 没回答的卡和当场看到的一样折成可展开的灰行
    if (m.event === "asked") return m.data.card ? { kind: "card", payload: m.data.card, reply: { skip: true } } : askedNote(m.data);
    return rowOf[m.event](m.data);
  }

  // 不再读这个对话：换页面、换对话时用。只是之后的事件不画了，后端照样把回复跑完。
  // 连接不在这里掐（请求可能还没送到，见 run）
  function leave() {
    epoch++;
  }

  // 停止按钮：让后端停下来；正在读的流随后自己收到 stopped、done，轮询的下一次看到它不忙了
  async function stop() {
    try {
      const res = await api("POST", base() + "/stop");
      stopping.value = res.busy && busy.value;
    } catch (e) {
      add({ kind: "error", text: errorText(e), retryable: false });
    }
  }

  // step 事件到了，flow 里放哪份稿：不在看稿就没有稿（之前的各版都不再能存）；
  // 在看稿、这一轮没出新稿（只是讨论）就沿用同一步现有的稿（上一次的 flow，刷新后是消息流里最新的那一版），
  // 否则卷页"看这条线"会因为 preview 没了而关掉
  function stepDraft(data, drafted, saving) {
    if (data.phase !== "review") {
      unliveDrafts(where().scope, saving);
      return { docs: [], preview: null };
    }
    if (drafted) return drafted;
    if (flow.value?.step_id === data.step_id && flow.value.docs?.length) return { docs: flow.value.docs, preview: flow.value.preview ?? null };
    const row = messages.value.findLast((m) => m.kind === "flow_draft" && m.live && m.scope === where().scope && m.task === data.step_id);
    return row ? { docs: row.docs, preview: row.preview } : { docs: [], preview: null };
  }

  function paint(history) {
    summarized.value = !!history.context_summarized;
    const rows = history.messages.map((m) => make(fromHistory(m)));
    const bad = history.unreadable_lines;
    return bad ? [make({ kind: "note", text: LABELS.unreadable(bad) }), ...rows] : rows;
  }

  async function load() {
    leave();
    const mine = epoch;
    busy.value = false;
    summarized.value = false;
    flow.value = null;
    messages.value = [];
    if (!where().sessionId) return;
    try {
      const history = await api("GET", historyPath());
      if (mine !== epoch) return;
      const shown = paint(history);
      messages.value = [...shown];
      if (history.busy) follow(history, shown); // 不等它：页面先画出来
      else if (history.pending) add(cardOf(history.pending));
    } catch (e) {
      if (mine === epoch) add({ kind: "error", text: errorText(e), retryable: false });
    }
  }

  // 回复还在后端跑：轮询历史直到跑完。只换历史画出来的那几行，页面自己放进来的行留着（排在后面）
  async function follow(first, shown) {
    const mine = epoch;
    busy.value = true;
    const waiting = add({ kind: "ai", text: "", streaming: true, wait: CHAT_SESSIONS.replying }); // 离开过又回来、回复还没完
    let seen = JSON.stringify(first.messages);
    while (mine === epoch) {
      await new Promise((resolve) => setTimeout(resolve, POLL_MS));
      if (mine !== epoch) return;
      let history;
      try {
        history = await api("GET", historyPath());
      } catch {
        continue; // 一次没取到不要紧，下一次再取
      }
      if (mine !== epoch) return;
      const now = JSON.stringify(history.messages);
      if (history.busy && now === seen) continue;
      seen = now;
      const old = new Set([...shown, waiting]);
      const others = messages.value.filter((m) => !old.has(m));
      shown = paint(history);
      messages.value = [...shown, ...(history.busy ? [waiting] : []), ...others];
      if (history.busy) continue;
      busy.value = false;
      if (history.pending) add(cardOf(history.pending));
      handlers.changed(); // 这轮回复可能改过内容
      loadNovels(); // 也可能改过书名（书架、侧栏、顶栏读这份列表）
      arrive(history.messages);
      return;
    }
  }

  // 离开过又回来、等到回复完成：这一轮（最后一句话之后）在作者眼前这个新故事卡页的卷里建出了卡，就带他过去
  function arrive(history) {
    const turn = history.slice(history.findLastIndex((m) => m.role === "user") + 1);
    const made = turn.find((m) => m.event === "card_created")?.data;
    const { scope, newCard } = where();
    if (made && made.undoable !== false && newCard && scope === `volume:${made.volume}`) handlers.cardCreated?.(made);
  }

  // 卡在哪一卷要查（writeRoute），所以跳转是异步的；note 等查到了再放
  async function openWrite({ card_ref, idea }) {
    const mine = epoch;
    const to = card_ref ? await writeRoute(where().novelId, card_ref, idea).catch(() => null) : null;
    if (mine !== epoch) return;
    const status = to ? handlers.go(to) : { ok: false };
    add({ kind: "note", text: status.ok ? "已带你去写章页" : NO_ROUTE_TEXT });
  }

  // 流式事件不带 uuid（退回、分叉、查看都靠它）：回复完重取历史，按角色和文字从后往前认到页面上的行上。
  // 不整个重画：页面自己放进来的行（报错、带路提示）要留在原位
  async function stamp() {
    const mine = epoch;
    let history;
    try {
      history = await api("GET", historyPath());
    } catch {
      return; // 这几行暂时没有操作按钮，下次打开对话就有
    }
    if (mine !== epoch) return;
    const used = new Set(messages.value.map((m) => m.uuid));
    const items = history.messages.filter((i) => i.uuid && !used.has(i.uuid));
    for (const row of messages.value.filter((m) => (m.kind === "user" || m.kind === "ai") && !m.uuid).reverse()) {
      const at = items.findLastIndex((i) => (i.role === "user" ? "user" : "ai") === row.kind && i.text.trim() === row.text.trim());
      if (at >= 0) row.uuid = items.splice(at, 1)[0].uuid;
    }
  }

  // 退回到某一句之前（书里那之后 AI 改的一起还原，返回没退的清单）、从某一句分叉（返回新对话）
  const rewind = async (uuid) => (await api("POST", base() + "/rewind", { uuid })).kept;
  const fork = (uuid) => api("POST", base() + "/fork", { uuid });

  // 一次流式请求。onRejected：服务器在开流前就拒绝时（还没产生任何内容）调用，让调用方撤回乐观更新。
  // 出错行记着自己的请求，"重试"重发的就是那一次，不是最近一次
  async function run(request) {
    const controller = new AbortController();
    busy.value = true;
    const mine = epoch;
    // 正在往里追加的 AI 行；遇到别的事件就封口，后面的字另起一段。
    // wait 有值（"AI 正在想"、"正在读取…"）时这行还没有字，画成等待气泡；第一个字到达时同一行变成回复气泡，没等到字就被收掉
    let text = null;
    const waiting = (label) => add({ kind: "ai", text: "", streaming: true, wait: label });
    let made = null; // 这轮建出的故事卡
    let drafted = null; // 这一轮收到的稿：flow_draft 先到、step 随后到，稿子跟着 step 一起放进 flow
    const saving = request.body?.move === "save"; // 这一轮是点了"存下"：之后不再等作者的那一版标成已存下

    const errorRow = (text, retryable) => add({ kind: "error", text, retryable, request });
    const seal = () => {
      if (text?.wait) remove(text);
      else if (text) text.streaming = false;
      text = null;
    };
    text = waiting(THINKING);
    const onEvent = ({ event, data }) => {
      // 作者已经走开：收到第一个事件说明请求送到了、回复开跑了，这时掐掉连接
      if (mine !== epoch) return controller.abort();
      if (event === "context_summarized") {
        summarized.value = true;
        return;
      }
      if (event === "token") {
        text ??= add({ kind: "ai", text: "", streaming: true });
        text.wait = "";
        text.text += data.text;
        return;
      }
      if (event === "working" || event === "thinking") {
        const label = event === "thinking" ? CHAT_SESSIONS.thinking : workingText(data.tool);
        if (text?.wait) text.wait = label;
        else {
          seal();
          text = waiting(label);
        }
        return;
      }
      seal();
      if (event === "flow_draft") {
        unliveDrafts(data.scope, saving);
        add(flowDraftRow({ ...data, live: true }));
        drafted = { docs: data.docs, preview: data.preview ?? null };
      } else if (event === "step") flow.value = { ...data, ...stepDraft(data, drafted, saving) };
      else if (event in thinkRows) {
        add(thinkRows[event](data));
        text = waiting(CHAT_SESSIONS.replying);
      } else if (event === "skill_read") {
        add(skillNote(data));
        text = waiting(THINKING);
      } else if (event === "draft") {
        add(draftRow(data)); // 还没写进库：页面内容没变，不用重取
        text = waiting(THINKING);
      } else if (event in rowOf) {
        if (event === "card_created") made = data;
        add(rowOf[event](data));
        handlers.changed();
        if (event === "book_changed") loadNovels();
        text = waiting(THINKING); // 工具做完了，模型接着说；没有下文时 done / 下一个事件会收掉
      } else if (event === "proposed") {
        handlers.changed(); // 待确认修改存进库里了：建议卡和页面顶部重取
        text = waiting(THINKING);
      } else if (event === "directions") {
        handlers.changed(); // 方向存进库里了：聊天里的方向卡和页面上的方向块重取
        text = waiting(THINKING);
      } else if (event === "planned") {
        handlers.changed(); // 只刷新页面（章表变了），不画"已改"行：这次规划不进撤销
        text = waiting(THINKING);
      } else if (event === "card") add(cardOf(data));
      else if (event === "stopped") add(stoppedNote());
      else if (event === "error") errorRow(data.message, !!request.retryable);
      else if (event === "open_write") openWrite(data);
      else if (event === "open_world") {
        const status = handlers.go(worldRoute(where().novelId));
        add({ kind: "note", text: !status.ok ? NO_ROUTE_TEXT : status.here ? "就在这里接着聊" : "已带你去世界观页" });
        if (status.ok) handlers.station(data.title);
      }
      // done 只是结束标记
    };

    try {
      await streamPost(request.path, request.body, { onEvent, signal: controller.signal });
    } catch (e) {
      seal();
      if (mine !== epoch) return;
      const rejected = e instanceof ApiError;
      if (rejected) request.onRejected?.(errorText(e));
      // 被拒绝又已经撤回了输入的（发言），重发同样的内容没有意义：让人改了再发
      errorRow(rejected ? errorText(e) : "连接中断了，请重试", !!request.retryable && !(rejected && request.onRejected));
    } finally {
      seal();
      if (mine === epoch) busy.value = false;
      if (mine === epoch) stamp();
      if (mine === epoch && made) handlers.cardCreated?.(made);
    }
  }

  // 这一刻作者面前的页面，随每次请求带给后端
  const page = () => {
    const { scope, newCard } = where();
    return { page_scope: scope, new_card_page: !!newCard };
  };

  // restore(原因)：被开流前拒绝时调用，把输入框里的字放回去
  // passed：这句话越过的待处理卡记录（见 flowRows.js）。记在这一行上，被拒绝撤掉这一行时卡也就回来了
  function send({ text, quote, modifier, notes, passed }, restore) {
    // notes 只在这一页的会话里显示（后端不存说明条，刷新后历史里没有）
    // AI 的卡没回答就直接说话：后端按没回答处理，这里把卡折起来
    const skipped = liveCards(messages.value);
    skipped.forEach((m) => (m.reply = m.payload.type === "question" ? { skip: true } : "ignored"));
    const row = add({ kind: "user", text, quote, modifier, passed, notes: notes?.map(({ label, text: note }) => ({ label, text: note })) });
    return run({
      retryable: true, // 重发答案可能让同一张卡答两次，所以只有"说话"能重试
      path: base(),
      body: {
        ...page(),
        text,
        quote: quote ? { ref: quote.ref, text: quote.text } : undefined,
        modifier: modifier ? { ref: modifier.ref } : undefined,
        notes: notes?.length ? notes.map(({ label, text: note }) => ({ label, text: note })) : undefined,
        passed: passed?.length ? passed : undefined,
      },
      onRejected: (reason) => {
        remove(row);
        skipped.forEach((m) => (m.reply = null));
        restore?.(reason);
      },
    }).then(() => skipped.forEach((m) => m.reply !== null && dropDraft(m.payload.draftKey)));
  }

  // 固定步骤里点按钮（save：存下进下一步；skip_step：丢掉未存的稿进下一步）。回复照常以 token 文字到达；存了稿，页面内容变了，所以结束后让页面重取。
  // page_scope 说明是哪一页的流程（世界观页的开书、整卷页的主线）
  function step(move) {
    return run({ retryable: false, path: base() + "/step", body: { move, page_scope: where().scope } }).then(() => handlers.changed());
  }

  function answer(card, value) {
    card.reply = value; // 先折起来；开流前被拒绝再展开
    const body = { ...page(), answer: value, interrupt_id: card.payload.interrupt_id };
    const onRejected = (reason) => {
      card.reply = null;
      reload(reason);
    };
    return run({ path: base() + "/answer", body, onRejected }).then(() => card.reply !== null && dropDraft(card.payload.draftKey));
  }

  // 回答被拒绝（多半是卡过时了）：重取历史，换成现在停着的那张
  async function reload(reason) {
    const loaded = load();
    const mine = epoch;
    await loaded;
    if (mine === epoch) add({ kind: "error", text: reason, retryable: false });
  }

  function retry(row) {
    if (busy.value) return;
    remove(row);
    row.request.body.retry = true; // 后端从已经记下的那句话接着跑，不再记一遍
    return run(row.request);
  }

  async function undo(row) {
    Object.assign(row, { busy: true, reason: "" });
    try {
      if (row.undoCall) await row.undoCall();
      else await api("POST", row.undoPath || `/novels/${encodeURIComponent(where().novelId)}/undo/${encodeURIComponent(row.changeId)}`);
      row.state = "undone";
      handlers.changed();
    } catch (e) {
      // 后端对"找不到"只回一个编号，没有说明；重新打开页面后撤销过的行会再出现，多半是这种情况
      row.reason = e.status === 404 ? "这次改动已经撤销过了，或者找不到记录" : errorText(e);
    } finally {
      row.busy = false;
    }
  }

  return { messages, busy, stopping, summarized, flow, add, remove, load, send, step, answer, retry, undo, stop, leave, rewind, fork };
}
