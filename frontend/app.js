// 极简前端：不依赖任何库。所有用户/模型生成的文本都用 textContent 写入，避免注入。
const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else e[k] = v;
  }
  for (const kid of kids) e.append(kid);
  return e;
};

let novelId = null;
let current = null; // 最近一次 GET /api/novels/{id} 的结果

async function api(method, path, body) {
  const res = await fetch("/api" + path, {
    method,
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    // 422 的 detail 是数组（Pydantic 校验错误），取第一条的说明
    const detail = Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail;
    throw new Error(`${data.error || res.status}: ${detail || ""}`);
  }
  return data;
}

function say(msg, ok = false) {
  $("status").textContent = msg;
  $("status").className = ok ? "ok" : "";
}

// 包一层：出错时显示在状态栏，按钮（一个或一组）在请求期间禁用（生成一章要等很久）
async function run(buttons, fn) {
  const btns = [].concat(buttons || []);
  btns.forEach((b) => (b.disabled = true));
  try {
    await fn();
  } catch (e) {
    say(e.message);
  } finally {
    btns.forEach((b) => (b.disabled = false));
  }
}

// ---------- 小说列表 ----------
async function loadList() {
  const list = await api("GET", "/novels");
  const ul = $("novel-list");
  ul.replaceChildren(
    ...list.map((n) =>
      el("li", { class: "novel" + (n.novel_id === novelId ? " active" : ""), onclick: () => openNovel(n.novel_id) }, n.title || "(无标题)")
    )
  );
}

$("new-novel").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const f = ev.target;
  run(null, async () => {
    const { novel_id } = await api("POST", "/novels", { title: f.title.value });
    f.reset();
    await loadList();
    await openNovel(novel_id);
  });
});

function clearPanels() {
  // 切换小说时必须清掉上一本的临时内容。
  renderReview(null);
  $("feedback").value = "";
  $("reader").textContent = "";
  $("instruction").value = "";
}

async function openNovel(id) {
  novelId = id;
  clearPanels();
  $("main").hidden = false;
  say("");
  await refresh(true);
  await loadList();
  await loadPending(); // 刷新页面、重启服务后，上次没处理完的章还在
}

// fillText：是否把设定、主要人物两个文本框也用服务器的值覆盖。平时不覆盖，否则改了设定没保存、
// 又去点别的按钮（加事实、确认事实……）触发 refresh，未保存的输入就丢了。
async function refresh(fillText = false) {
  // 请求回来时用户可能已经切到别的小说：丢弃过期的响应，避免界面显示 A、写入却发给 B。
  const id = novelId;
  const data = await api("GET", `/novels/${id}`);
  if (id !== novelId) return;
  current = data;
  render(fillText);
}

// ---------- 渲染 ----------
function render(fillText) {
  const s = current.state;
  $("novel-title").textContent = s.title;
  if (fillText) {
    $("setting").value = s.setting;
    $("characters").value = s.characters;
  }
  renderFacts(s.facts);
  renderChapters(current.chapters);
}

function renderFacts(facts) {
  $("facts").replaceChildren(
    ...(facts.length
      ? facts.map((f) =>
          el(
            "div",
            { class: "fact card" + (f.confirmed ? "" : " unconfirmed") },
            `[第${f.chapter_no}章] ${f.text} `,
            f.confirmed ? el("em", {}, "已确认 ") : el("button", { onclick: () => confirmFact(f.id) }, "确认"),
            el("button", { onclick: () => deleteFact(f.id) }, "删除")
          )
        )
      : ["（还没有事实）"])
  );
}

function confirmFact(id) {
  run(null, async () => {
    await api("POST", `/novels/${novelId}/facts/confirm`, { fact_ids: [id] });
    await refresh();
  });
}
function deleteFact(id) {
  run(null, async () => {
    await api("DELETE", `/novels/${novelId}/facts/${id}`);
    await refresh();
  });
}

function renderChapters(chapters) {
  $("chapter-list").replaceChildren(
    ...chapters.map((c) => el("li", { class: "chapter", onclick: () => readChapter(c.no) }, `第${c.no}章 ${c.title}`))
  );
}

async function readChapter(no) {
  const id = novelId;
  const c = await api("GET", `/novels/${id}/chapters/${no}`);
  if (id !== novelId) return;
  $("reader").textContent = `第${c.no}章 ${c.title}\n\n${c.body}`;
}

// ---------- 设定编辑 ----------
const save = (btn, name) =>
  $(btn).addEventListener("click", (ev) =>
    run(ev.target, async () => {
      await api("PUT", `/novels/${novelId}/sections/${name}`, { body: $(name).value });
      say("已保存", true);
      await refresh();
    })
  );
save("save-setting", "setting");
save("save-characters", "characters");

$("fact-form").addEventListener("submit", (ev) => {
  ev.preventDefault();
  const f = ev.target;
  run(null, async () => {
    await api("POST", `/novels/${novelId}/facts`, { chapter_no: Number(f.chapter_no.value), text: f.text.value });
    f.text.value = "";
    await refresh();
  });
});

// ---------- 生成与审阅章节 ----------
// pending：服务器上等待审阅的那一章（暂停时返回的内容），null 表示没有。审阅区只是它的展示。
let pending = null;

function renderReview(p) {
  pending = p;
  $("review").hidden = !p;
  if (!p) {
    for (const id of ["review-title", "draft", "check", "new-facts"]) $(id).replaceChildren();
    return;
  }
  $("review-title").textContent = `${p.draft.title}${p.revision ? `（第 ${p.revision} 次重写）` : ""}`;
  $("draft").textContent = p.draft.body;
  renderCheck(p);
  $("new-facts").replaceChildren(
    ...(p.draft.new_facts.length
      ? p.draft.new_facts.map((t) => el("label", {}, el("input", { type: "checkbox" }), ` ${t}`))
      : ["（本章没有新事实）"])
  );
}

// 吃书检查只是提醒：冲突并排显示（左：被违背的已确认事实，右：本章里与之矛盾的原文），是否保存由用户决定
function renderCheck(p) {
  const box = $("check");
  if (!p.checked_facts.length) {
    box.replaceChildren(el("p", { class: "hint" }, "尚无已确认事实可核对，本章没有做吃书检查。"));
    return;
  }
  const text = new Map(p.checked_facts.map((f) => [f.id, f.text]));
  const conflicts = p.verdicts.filter((v) => v.verdict === "conflict");
  if (!conflicts.length) {
    box.replaceChildren(el("p", { class: "hint" }, `已核对 ${p.checked_facts.length} 条已确认事实，未发现冲突。`));
    return;
  }
  box.replaceChildren(
    el("p", { class: "warn" }, `发现 ${conflicts.length} 处可能的冲突（检查模型可能误判，是否保存由你决定）`),
    ...conflicts.map((v) =>
      el(
        "div",
        { class: "card conflict pair" },
        el("div", {}, el("b", {}, `已确认事实 #${v.fact_id}`), text.get(v.fact_id) || ""),
        el("div", {}, el("b", {}, "本章原文"), v.quote)
      )
    )
  );
}

async function loadPending() {
  const id = novelId;
  const p = await api("GET", `/novels/${id}/chapters/pending`);
  if (id !== novelId) return;
  renderReview(p.pending ? p : null);
}

$("generate").addEventListener("click", (ev) => {
  if (pending) return say("有一章正在等待审阅，请先同意、重新写或放弃。");
  run(ev.target, async () => {
    say("正在写作并检查设定一致性，需要一两分钟……", true);
    const id = novelId;
    const r = await api("POST", `/novels/${id}/chapters/generate`, { instruction: $("instruction").value });
    if (id !== novelId) return; // 生成期间用户切走了：草稿留在服务器上，回到这本小说时由 loadPending 找回
    renderReview(r);
    say("草稿写好了，请审阅后决定。", true);
  });
});

// 三个决定共用：提交、按结果更新界面。失败时不动用户写的修改意见；
// 失败后重新问一次服务器，待审阅的章已经不在了（例如重写时模型报错）就收起审阅区。
function submitReview(decision, busyMsg) {
  const buttons = [$("approve"), $("revise"), $("discard"), $("generate")];
  run(buttons, async () => {
    const id = novelId;
    say(busyMsg, true);
    let r;
    try {
      r = await api("POST", `/novels/${id}/chapters/review`, decision);
    } catch (e) {
      if (id !== novelId) return;
      const p = await api("GET", `/novels/${id}/chapters/pending`).catch(() => null);
      if (id === novelId && p && !p.pending) {
        renderReview(null); // 修改意见留在输入框里，没有清掉
        throw new Error(`${e.message}（待审阅的草稿已不在，请重新生成）`);
      }
      throw e;
    }
    if (id !== novelId) return;
    if (r.pending) {
      renderReview(r);
      $("feedback").value = "";
      say("已按意见重写，请再次审阅。", true);
      return;
    }
    renderReview(null);
    $("feedback").value = "";
    if (!r.saved) return say("已放弃这一章，没有保存。", true);
    say(`第${r.chapter.no}章已保存。`, true);
    try {
      await refresh();
      await readChapter(r.chapter.no);
    } catch (e) {
      say(`已保存，但刷新失败，请重新打开本书：${e.message}`);
    }
  });
}

$("approve").addEventListener("click", () => {
  const boxes = [...$("new-facts").querySelectorAll("input")];
  const accepted = boxes.flatMap((b, i) => (b.checked ? [i] : []));
  submitReview({ action: "approve", accepted }, "正在保存……");
});
$("revise").addEventListener("click", () => {
  const feedback = $("feedback").value.trim();
  if (!feedback) return say("请先写下修改意见。");
  submitReview({ action: "revise", feedback }, "正在按意见重写并重新检查，需要一两分钟……");
});
$("discard").addEventListener("click", () => submitReview({ action: "discard" }, "正在放弃……"));
$("pick-all").addEventListener("click", () => {
  const boxes = [...$("new-facts").querySelectorAll("input")];
  const all = boxes.some((b) => !b.checked);
  boxes.forEach((b) => (b.checked = all));
});

// ---------- 标签页 ----------
$("tabs").addEventListener("click", (ev) => {
  const tab = ev.target.dataset.tab;
  if (!tab) return;
  for (const b of $("tabs").children) b.classList.toggle("active", b.dataset.tab === tab);
  for (const sec of document.querySelectorAll("main > section")) sec.hidden = sec.id !== "tab-" + tab;
});

loadList().catch((e) => say(e.message));
