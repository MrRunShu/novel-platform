import { ref, reactive, computed } from "vue";
import { ApiError, api, errorText } from "./api.js";
import { CHAT_SESSIONS, LABELS, LINES } from "./labels.js";
import { NO_ROUTE_TEXT } from "./navigation.js";
import { hideRefs, linesPath, worldRoute, writeRoute } from "./nodes.js";
import { refreshSuggestions } from "./stores/chat.js";
import { streamPost } from "./stream.js";

// 一个对话（一个 session）的全部状态和动作：还原历史、发送、回答卡、撤销、中止。
// where() 返回当前 {novelId, scope, sessionId}：sessionId 是对话本身（属于书，换页面不变），scope 是作者此刻在哪个页面（随页面变，每次发话都带给后端，决定 AI 有哪些工具）；
// 没有 sessionId（还没建对话）时没有历史可还原，也不能发；handlers：changed() 内容被改了，go(path) 要换页面（返回 {ok, here}，见 navigation.js），
// flow(res) 聊天 agent 替作者答了补完流程的问题卡，res 是流程的下一步（交给 flowSession.take）。
// 消息的 kind：user、ai、change（已改/已新建，可撤销）、note、error、card。流程（flowSession）也往这里加消息。
// "已改 / 已新建"那一行（带撤销）：聊天事件和页面（写完一章）放进来的都是这个形状
// undoPath：撤销走哪个接口；不给就是通用的 /undo/<change_id>（按批注改的计划格子有自己的撤销，见 flowSession.applyNotes）；
// 行上有 undoCall（异步函数）时撤销就是调它（卷纲放出的一批建议节拍、几个节拍合成的建议卡）
export const changeRow = (verb, what, changeId, undoPath = "") => ({ kind: "change", verb, what, changeId, undoPath, state: "applied", busy: false, reason: "" });

// 卷纲落笔后放出的一批建议节拍："已新增 N 个建议节拍"一行；撤销就是把这批节拍都拒绝掉，走拒绝待确认对象的同一个接口（/pending）。
// 问答流程（flowSession）和"采纳卷纲建议"（suggestionSession）共用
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
const WORKING = {
  read_content: "正在读取…",
  edit_content: "正在修改…",
  create_node: "正在新建…",
  plan_card_chapters: "正在规划章节…",
  read_abilities: "正在读取…",
  read_skill: "正在查技巧…",
  list_skills: "正在查技巧…",
  propose_abilities: "正在整理建议…",
  propose_lines: "正在整理线…",
  propose_directions: "正在想方向…",
  propose_beats: "正在提节拍…",
  start_write_chapter: "正在准备写章…",
  start_worldbuild: "正在开始补完…",
  answer_pending_question: "正在记录你的回答…",
};
const workingText = (tool) => WORKING[tool] ?? "正在处理…";

export function useChatSession(where, handlers) {
  const messages = ref([]);
  const busy = ref(false);
  // 聊天 agent 等回答的卡会锁住输入框；流程的卡（问题卡、确认卡）都不挡着作者说话：说话时问题卡折起来（见 flowSession.fold）
  const pending = computed(() => messages.value.some((m) => m.kind === "card" && m.reply === null && m.payload.source !== "flow"));
  let abort = null;
  let epoch = 0; // 换了对话后，旧请求的结果不能再写进来
  let seq = 0;

  const base = () => {
    const { novelId, sessionId } = where();
    return `/novels/${encodeURIComponent(novelId)}/chat/${encodeURIComponent(sessionId)}`;
  };
  const add = (message) => {
    const made = reactive({ id: ++seq, ...message });
    messages.value.push(made);
    return made;
  };

  const remove = (row) => {
    messages.value = messages.value.filter((m) => m !== row);
  };

  const rowOf = {
    changed: (d) => changeRow("已改", hideRefs(d.summary), d.change_id),
    node_created: (d) => changeRow("已新建", createdWhat(d), d.change_id),
  };
  // AI 查过技巧：一行小字，只写技巧名，不放原文；不是内容改动，所以不触发页面重取
  const skillNote = (d) => ({ kind: "note", quiet: true, text: CHAT_SESSIONS.skillRead(d.names) });
  const cardOf = (payload) => ({ kind: "card", payload, reply: null });
  const stoppedNote = () => ({ kind: "note", quiet: true, text: "已停止" });
  const askedNote = (d) => ({ kind: "note", quiet: true, text: [d.text || d.questions.join("；"), d.skipped ? "没有回答" : d.answers.join("；") || d.label].join(" → ") });

  function fromHistory(m) {
    if (m.role === "user") return { kind: "user", text: m.text, quote: m.quote, modifier: m.modifier };
    if (m.role === "assistant") return { kind: "ai", text: m.text };
    if (m.event === "skill_read") return skillNote(m.data);
    if (m.event === "stopped") return stoppedNote();
    if (m.event === "asked") return askedNote(m.data);
    return rowOf[m.event](m.data);
  }

  // 只是不再读这条流：换页面、换对话时用，后端照样把回复跑完
  function leave() {
    abort?.abort();
  }

  // 停止按钮：让后端停下来；这条流随后自己收到 stopped、done
  async function stop() {
    try {
      await api("POST", base() + "/stop");
    } catch (e) {
      add({ kind: "error", text: errorText(e), retryable: false });
    }
  }

  async function load() {
    const mine = ++epoch;
    leave();
    abort = null;
    busy.value = false;
    messages.value = [];
    if (!where().sessionId) return;
    try {
      const history = await api("GET", base());
      if (mine !== epoch) return;
      history.messages.forEach((m) => add(fromHistory(m)));
      if (history.pending) add(cardOf(history.pending));
    } catch (e) {
      if (mine === epoch) add({ kind: "error", text: errorText(e), retryable: false });
    }
  }

  // 卡在哪一卷要查（writeRoute），所以跳转是异步的；note 等查到了再放
  async function openWrite({ card_ref, idea }) {
    const mine = epoch;
    const to = card_ref ? await writeRoute(where().novelId, card_ref, idea).catch(() => null) : null;
    if (mine !== epoch) return;
    const status = to ? handlers.go(to) : { ok: false };
    add({ kind: "note", text: status.ok ? "已带你去写章页" : NO_ROUTE_TEXT });
  }

  // 一次流式请求。onRejected：服务器在开流前就拒绝时（还没产生任何内容）调用，让调用方撤回乐观更新。
  // 出错行记着自己的请求，"重试"重发的就是那一次，不是最近一次
  async function run(request) {
    const controller = new AbortController();
    abort = controller;
    busy.value = true;
    const mine = epoch;
    // 正在往里追加的 AI 行；遇到别的事件就封口，后面的字另起一段。
    // wait 有值（"AI 正在想"、"正在读取…"）时这行还没有字，画成等待气泡；第一个字到达时同一行变成回复气泡，没等到字就被收掉
    let text = null;
    const waiting = (label) => add({ kind: "ai", text: "", streaming: true, wait: label });

    const errorRow = (text, retryable) => add({ kind: "error", text, retryable, request });
    const seal = () => {
      if (text?.wait) remove(text);
      else if (text) text.streaming = false;
      text = null;
    };
    text = waiting(THINKING);
    const onEvent = ({ event, data }) => {
      if (event === "context_summarized") return; // 提示行按历史里的 context_summarized 画
      if (event === "token") {
        text ??= add({ kind: "ai", text: "", streaming: true });
        text.wait = "";
        text.text += data.text;
        return;
      }
      if (event === "working") {
        if (text?.wait) text.wait = workingText(data.tool);
        else {
          seal();
          text = waiting(workingText(data.tool));
        }
        return;
      }
      seal();
      if (event === "skill_read") {
        add(skillNote(data));
        text = waiting(THINKING);
      } else if (event in rowOf) {
        add(rowOf[event](data));
        handlers.changed();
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
      else if (event === "flow") {
        handlers.flow?.(data.result);
        text = waiting(THINKING);
      }
      else if (event === "error") errorRow(data.message, !!request.retryable);
      else if (event === "open_write") openWrite(data); else if (event === "open_world") {
        const status = handlers.go(worldRoute(where().novelId));
        add({ kind: "note", text: !status.ok ? NO_ROUTE_TEXT : status.here ? "已回到世界观补完" : "已带你去世界观补完" });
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
      if (abort === controller) {
        abort = null;
        busy.value = false;
      }
    }
  }

  // 这一刻作者面前的页面，随每次请求带给后端
  const page = () => {
    const { scope, cardVisible, newCard } = where();
    return { page_scope: scope, pending_card_visible: !!cardVisible, new_card_page: !!newCard };
  };

  // restore(原因)：被开流前拒绝时调用，把输入框里的字放回去
  function send({ text, quote, modifier, notes }, restore) {
    // notes 只在这一页的会话里显示（后端不存说明条，刷新后历史里没有）
    const row = add({ kind: "user", text, quote, modifier, notes: notes?.map(({ label, text: note }) => ({ label, text: note })) });
    return run({
      retryable: true, // 重发答案可能让同一张卡答两次，所以只有"说话"能重试
      path: base(),
      body: {
        ...page(),
        text,
        quote: quote ? { ref: quote.ref, text: quote.text } : undefined,
        modifier: modifier ? { ref: modifier.ref } : undefined,
        notes: notes?.length ? notes.map(({ label, text: note }) => ({ label, text: note })) : undefined,
      },
      onRejected: (reason) => {
        remove(row);
        restore?.(reason);
      },
    });
  }

  function answer(card, value) {
    card.reply = value; // 先折起来；开流前被拒绝再展开
    return run({ path: base() + "/answer", body: { ...page(), answer: value }, onRejected: () => (card.reply = null) });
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

  return { messages, busy, pending, add, remove, load, send, answer, retry, undo, stop, leave };
}
