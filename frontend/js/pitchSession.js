import { computed, ref } from "vue";
import { api, errorText } from "./api.js";
import { dropDraft, readDraft, writeDraft } from "./cardDrafts.js";
import { changeRow } from "./chatSession.js";
import { LABELS } from "./labels.js";
import { latestOnly } from "./latest.js";
import { loadNovels, novels, renameNovel } from "./stores/novel.js";

const L = LABELS.pitch;
const REQUEST_TIMEOUT_MS = 60000; // 候选要调模型：失败或太久都当没有候选，不拦着作者往下走

const novelPath = (id) => `/novels/${encodeURIComponent(id)}`;

// 一次问一题的候选卡（卖点、书名共用）：点"选这个"就定下这个候选，可先点"改几个字"改了再选。
// 返回 {card: 放进聊天的那一行, picked: 作者定下的文字的 Promise}；点"跳过"是空串。
// regenerate 是异步函数，返回新的候选 [{text, sub?}]，卡上的"换一批"调它。
// typed 是卡上还没提交的字 {edits: {候选原文: 改过的字}, own: "我来填"里的字}，卡把改动交给 remember 记下。
// 卡由 flowSession.answer 回调 onPick；它不属于补完的站，所以回答后折成一行（fold）。
function askOption(chat, { header, question, stationLine, subLabel, placeholder, foldTitle, candidates, regenerate, typed, remember }) {
  let row;
  const picked = new Promise((resolve) => {
    row = chat.add({
      kind: "card",
      reply: null,
      payload: {
        type: "pitch",
        source: "flow",
        card: { questions: [{ id: "pick", header, question }] },
        stationLine,
        subLabel,
        placeholder,
        candidates,
        typed,
        remember,
        foldTitle,
        folded: false, // 作者没选、直接在输入框说话时折成一行（见 useBookPitch 的 fold）
        unfold: () => (row.payload.folded = false),
        regenerate: async () => {
          row.payload.candidates = await regenerate();
        },
        onPick: (value) => resolve(value.answers?.pick?.text ?? ""),
        fold: (value) => {
          const text = value.answers?.pick?.text;
          return { title: foldTitle, summary: text || L.skipped, state: text ? "done" : "skip" };
        },
      },
    });
  });
  return { card: row, picked };
}

// 一张候选卡离开页面后要找回的东西：这一批候选和作者还没提交的字（改过哪几个字总得对着原来那批候选）。
// list 是上次存下的那批，没有就是空数组；定了或跳过后 drop
function keptCard(id, step) {
  const key = JSON.stringify([id, "pitch", step]);
  const saved = readDraft(key) ?? {};
  const kept = { list: saved.list ?? [], typed: saved.typed ?? { edits: {}, own: "" } };
  const write = () => writeDraft(key, kept);
  return {
    ...kept,
    keepList: (list) => ((kept.list = list), write()),
    keepTyped: (typed) => ((kept.typed = typed), write()),
    drop: () => dropDraft(key),
  };
}

// 返回 call() 的结果；失败或超时返回 fallback
async function orFallback(call, fallback) {
  const timeout = new Promise((resolve) => setTimeout(resolve, REQUEST_TIMEOUT_MS, fallback));
  try {
    return await Promise.race([call(), timeout]);
  } catch {
    return fallback;
  }
}

// 补完第 1 站（故事核与卖点）走完后：先挑卖点（一选定就写进大纲），再挑书名。
// 还欠哪一步记在后端（GET pitch-step："point"、"title"、""），所以中途离开后回来能接着挑。
// chat 是 useChatSession 的返回；getNovelId() 当前书；onChanged() 书名或大纲变了，页面要重新取数据。
// owed 是现在欠着、又没在挑的那一步（页面据此放常驻入口）；run() 从欠着的那一步挑起，补完流程里走完第 1 站时、点入口时都调它。
export function useBookPitch(chat, getNovelId, onChanged) {
  let epoch = 0; // 换了对话后，还在等的请求不能再往新对话里放卡
  let pending = null; // 正在等作者挑的那张候选卡
  const step = ref("");
  const running = ref(false);
  const beginRefresh = latestOnly();
  const owed = computed(() => (running.value ? "" : step.value));

  const reset = () => {
    ++epoch;
    pending = null;
    step.value = "";
    running.value = false;
  };
  // 作者没挑、直接在输入框说话：候选卡折成一行不占位置，仍停在这张卡上等，点开再挑了才往下走
  const fold = () => {
    if (pending) pending.payload.folded = true;
  };
  async function ask(kept, options) {
    const row = askOption(chat, { ...options, typed: kept.typed, remember: kept.keepTyped });
    pending = row.card;
    try {
      const picked = await row.picked;
      kept.drop();
      return picked;
    } finally {
      if (pending === row.card) pending = null;
    }
  }

  const readStep = async (id) => {
    try {
      return (await api("GET", `${novelPath(id)}/pitch-step`)).step;
    } catch {
      return ""; // 查不到就当不欠：挑卖点和书名只是顺带的一步
    }
  };
  async function refresh() {
    const isLatest = beginRefresh();
    const mine = epoch;
    const now = await readStep(getNovelId());
    if (isLatest() && mine === epoch) step.value = now;
  }
  const skip = (id) => api("POST", `${novelPath(id)}/pitch-skip`).catch(() => {}); // 没记上只是下次还会问

  const fetchPitches = (id) => orFallback(async () => (await api("POST", `${novelPath(id)}/pitches`)).pitches, []);
  const fetchNames = (id) => orFallback(async () => (await api("POST", `${novelPath(id)}/name-suggestions`)).names, []);

  async function thinkingWhile(text, call) {
    const row = chat.add({ kind: "note", live: true, text });
    const result = await call();
    chat.remove(row);
    return result;
  }

  // fromFlow：是补完流程里顺着走到的（后面紧接着第 2 站），不是作者点入口回来挑的
  async function run({ fromFlow = false } = {}) {
    if (running.value) return;
    const mine = epoch;
    running.value = true;
    try {
      const id = getNovelId();
      let now = await readStep(id);
      if (mine !== epoch) return;
      let noPoint = false;
      if (now === "point") ({ next: now, skipped: noPoint } = await pickPoint(id, mine, fromFlow));
      if (now === "title" && mine === epoch) await pickTitle(id, mine, fromFlow, noPoint);
    } finally {
      if (mine === epoch) {
        await refresh();
        if (mine === epoch) running.value = false;
      }
    }
  }

  // 返回 {next: 接下来要挑的步骤, skipped: 卖点是不是跳过的}
  async function pickPoint(id, mine, fromFlow) {
    const kept = keptCard(id, "point");
    const pitches = kept.list.length ? kept.list : await thinkingWhile(L.thinking, () => fetchPitches(id));
    if (mine !== epoch) return { next: "" };
    if (!pitches.length) {
      if (!fromFlow) chat.add({ kind: "note", text: L.noCandidates });
      return { next: "" };
    }
    kept.keepList(pitches);
    chat.add({ kind: "ai", text: L.intro });
    const asPoints = (list) => list.map((p) => ({ text: p.point, sub: p.ask }));
    let shown = pitches;
    const point = await ask(kept, {
      header: L.pointHeader,
      question: L.pointHeader,
      stationLine: L.pointLine,
      subLabel: L.pointAsk,
      placeholder: L.pointPlaceholder,
      foldTitle: L.pointFold,
      candidates: asPoints(pitches),
      regenerate: async () => {
        const again = await fetchPitches(id);
        if (again.length) shown = again; // 没拿到新的就留着旧的
        kept.keepList(shown);
        return asPoints(shown);
      },
    });
    if (mine !== epoch) return { next: "" };
    if (!point) {
      await skip(id);
      return { next: await readStep(id), skipped: true }; // 只跳过卖点：书名还没起的话接着挑
    }
    // 作者自己写的卖点和候选对不上时，不乱配一条无关的核心定位：空串让后端保留大纲里原来的那一行
    const positioning = shown.find((p) => p.point === point)?.positioning ?? "";
    return { next: (await savePoint(id, point, positioning)) ? "title" : "" };
  }

  // noPoint：卖点是跳过的，开场白和收尾的话不能说它定了、写进大纲了
  async function pickTitle(id, mine, fromFlow, noPoint) {
    const kept = keptCard(id, "title");
    const names = kept.list.length ? kept.list : await thinkingWhile(L.thinkingNames, () => fetchNames(id));
    if (mine !== epoch) return;
    kept.keepList(names);
    chat.add({ kind: "ai", text: noPoint ? L.namesIntroNoPoint : L.namesIntro });
    const asNames = (list) => list.map((text) => ({ text }));
    const title = await ask(kept, {
      header: L.nameHeader,
      question: L.nameHeader,
      stationLine: L.nameLine,
      placeholder: L.namePlaceholder,
      foldTitle: L.nameFold,
      candidates: asNames(names),
      regenerate: async () => {
        const again = await fetchNames(id);
        const shown = again.length ? again : names;
        kept.keepList(shown);
        return asNames(shown);
      },
    });
    if (mine !== epoch) return;
    if (!title.trim()) await skip(id);
    else await saveTitle(id, title.trim(), fromFlow, noPoint);
  }

  // 写库失败放一行带"重试"的错误；返回有没有写成
  async function saving(write) {
    try {
      await write();
      onChanged();
      return true;
    } catch (e) {
      const row = chat.add({ kind: "error", text: errorText(e) });
      row.onRetry = async () => {
        chat.remove(row);
        if (await saving(write)) refresh();
      };
      return false;
    }
  }

  // 卖点和核心定位进大纲
  const savePoint = (id, point, positioning) =>
    saving(async () => {
      const res = await api("POST", `${novelPath(id)}/pitch-apply`, { point, positioning, title: "" });
      chat.add(changeRow(L.changed, L.changedPoint, res.change_id));
    });

  const saveTitle = (id, title, fromFlow, noPoint) =>
    saving(async () => {
      await loadNovels();
      const before = novels.list.find((b) => b.novel_id === id)?.title ?? "";
      await renameNovel(id, title);
      const row = chat.add(changeRow(L.changed, L.changedName, ""));
      row.undoCall = () => renameNovel(id, before);
      chat.add({ kind: "ai", text: !fromFlow ? L.doneLater : noPoint ? L.doneNoPoint : L.done });
    });

  return { reset, fold, run, refresh, owed, running };
}
