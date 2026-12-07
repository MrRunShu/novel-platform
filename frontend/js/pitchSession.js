import { computed, ref } from "vue";
import { api, errorText } from "./api.js";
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
// 卡由 flowSession.answer 回调 onPick；它不属于补完的站，所以回答后折成一行（fold）。
function askOption(chat, { header, question, stationLine, subLabel, placeholder, foldTitle, candidates, regenerate }) {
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
  async function ask(options) {
    const row = askOption(chat, options);
    pending = row.card;
    try {
      return await row.picked;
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
      if (now === "point") now = await pickPoint(id, mine, fromFlow);
      if (now === "title" && mine === epoch) await pickTitle(id, mine, fromFlow);
    } finally {
      if (mine === epoch) {
        await refresh();
        if (mine === epoch) running.value = false;
      }
    }
  }

  // 返回接下来要挑的步骤
  async function pickPoint(id, mine, fromFlow) {
    const pitches = await thinkingWhile(L.thinking, () => fetchPitches(id));
    if (mine !== epoch) return "";
    if (!pitches.length) {
      if (!fromFlow) chat.add({ kind: "note", text: L.noCandidates });
      return "";
    }
    chat.add({ kind: "ai", text: L.intro });
    const asPoints = (list) => list.map((p) => ({ text: p.point, sub: p.ask }));
    let shown = pitches;
    const point = await ask({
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
        return asPoints(shown);
      },
    });
    if (mine !== epoch) return "";
    if (!point) {
      await skip(id);
      return "";
    }
    // 作者自己写的卖点和候选对不上时，不乱配一条无关的核心定位：空串让后端保留大纲里原来的那一行
    const positioning = shown.find((p) => p.point === point)?.positioning ?? "";
    return (await savePoint(id, point, positioning)) ? "title" : "";
  }

  async function pickTitle(id, mine, fromFlow) {
    const names = await thinkingWhile(L.thinkingNames, () => fetchNames(id));
    if (mine !== epoch) return;
    chat.add({ kind: "ai", text: L.namesIntro });
    const asNames = (list) => list.map((text) => ({ text }));
    const title = await ask({
      header: L.nameHeader,
      question: L.nameHeader,
      stationLine: L.nameLine,
      placeholder: L.namePlaceholder,
      foldTitle: L.nameFold,
      candidates: asNames(names),
      regenerate: async () => {
        const again = await fetchNames(id);
        return asNames(again.length ? again : names);
      },
    });
    if (mine !== epoch) return;
    if (!title.trim()) await skip(id);
    else await saveTitle(id, title.trim(), fromFlow);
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

  const saveTitle = (id, title, fromFlow) =>
    saving(async () => {
      await loadNovels();
      const before = novels.list.find((b) => b.novel_id === id)?.title ?? "";
      await renameNovel(id, title);
      const row = chat.add(changeRow(L.changed, L.changedName, ""));
      row.undoCall = () => renameNovel(id, before);
      chat.add({ kind: "ai", text: fromFlow ? L.done : L.doneLater });
    });

  return { reset, fold, run, refresh, owed, running };
}
