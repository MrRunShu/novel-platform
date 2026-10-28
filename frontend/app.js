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
  $('docs').replaceChildren();
  $('world').replaceChildren();
}

async function openNovel(id) {
  novelId = id;
  clearPanels();
  $("main").hidden = false;
  say("");
  await refresh(true);
  await loadList();
  await loadPending(); // 刷新页面、重启服务后，上次没处理完的章还在
  await loadWorldPending(); // 没补完的世界观也在
}

// fillText：是否把各份设定的文本框也用服务器的值覆盖（重新 loadDocs）。平时不覆盖，否则改了设定没保存、
// 又去点别的按钮触发 refresh，未保存的输入就丢了。
async function refresh(fillText = false) {
  // 请求回来时用户可能已经切到别的小说：丢弃过期的响应，避免界面显示 A、写入却发给 B。
  const id = novelId;
  const data = await api("GET", `/novels/${id}`);
  if (id !== novelId) return;
  current = data;
  render();
  if (fillText) await loadDocs();
}

// ---------- 渲染 ----------
function render() {
  $("novel-title").textContent = current.title;
  renderChapters(current.chapters);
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
// 每份设定一个文本框加一个保存按钮，按 GET /docs 返回的键（顺序即显示顺序）动态生成。
async function loadDocs() {
  const id = novelId;
  const docs = await api('GET', `/novels/${id}/docs`);
  if (id !== novelId) return;
  $('docs').replaceChildren(
    ...Object.entries(docs).flatMap(([name, text]) => {
      const area = el('textarea', { rows: 10, value: text });
      const btn = el('button', {
        textContent: `保存${name}`,
        onclick: () =>
          run(btn, async () => {
            await api('PUT', `/novels/${id}/docs/${encodeURIComponent(name)}`, { body: area.value });
            say('已保存', true);
          }),
      });
      return [el('label', { textContent: name }), area, btn];
    })
  );
}

// ---------- 世界观补完 ----------
// p 是服务器上的暂停内容（kind：question / step_review / final / error），界面只是它的展示。
function sendWorld(btn, reply) {
  run(btn, async () => {
    const id = novelId;
    const r = await api('POST', `/novels/${id}/worldbuild/reply`, reply);
    if (id !== novelId) return;
    renderWorld(r);
    await loadDocs();
  });
}

const worldBtn = (text, reply) => el('button', { textContent: text, onclick: (ev) => sendWorld(ev.target, reply()) });

function renderCard(box, p) {
  const fields = p.card.questions.map((q) => {
    const inputs = q.options.map((o) =>
      el('label', { title: o.description }, el('input', { type: q.multi ? 'checkbox' : 'radio', name: q.id, value: o.label }), ` ${o.label}：${o.description}`)
    );
    const text = el('input', { placeholder: '自己写（可选）' });
    box.append(el('div', { class: 'card' }, el('b', { textContent: `${q.header}：${q.question}` }), ...inputs, text));
    return { q, text };
  });
  const collect = () => ({
    action: 'answer',
    answers: Object.fromEntries(
      fields.map(({ q, text }) => [
        q.id,
        { choices: [...box.querySelectorAll(`input[name="${q.id}"]:checked`)].map((i) => i.value), text: text.value },
      ])
    ),
  });
  box.append(
    worldBtn('提交', collect),
    worldBtn('跳过', () => ({ action: 'skip' })),
    worldBtn('剩下的你定', () => ({ action: 'rest_auto' }))
  );
  if (p.index > 0) box.append(worldBtn('返回上一步', () => ({ action: 'back' })));
}

function renderWorld(p) {
  const box = $('world');
  box.replaceChildren();
  if (p.done) return say('世界观补完完成。', true);
  if (!p.pending) return;
  box.append(el('h3', { textContent: `步骤 ${p.index + 1}/${p.total}：${p.step}` }));
  if (p.kind === 'question') return renderCard(box, p);
  if (p.kind === 'error') {
    box.append(el('p', { class: 'warn', textContent: `出错了：${p.message}。请再点一次。` }), worldBtn('重试', () => ({ action: 'retry' })));
    return;
  }
  if (p.kind === 'step_review') {
    for (const [name, text] of Object.entries(p.docs)) box.append(el('b', { textContent: name }), el('div', { class: 'card', textContent: text }));
    if (p.suggestions.length) box.append(el('details', {}, el('summary', { textContent: '模型的建议' }), el('ul', {}, ...p.suggestions.map((s) => el('li', { textContent: s })))));
    const feedback = el('input', { placeholder: '不满意？写下修改意见' });
    box.append(
      worldBtn('同意，下一步', () => ({ action: 'approve' })),
      feedback,
      el('button', { textContent: '反对并重写', onclick: (ev) => (feedback.value.trim() ? sendWorld(ev.target, { action: 'object', feedback: feedback.value }) : say('请先写下修改意见。')) })
    );
    return;
  }
  // final：通读结果只是提醒，是否确定由作者决定
  box.append(el('p', { textContent: p.issues.length ? `通读发现 ${p.issues.length} 处可能的问题：` : '通读没有发现明显的问题。' }));
  for (const i of p.issues) box.append(el('div', { class: 'card conflict', textContent: `【${i.doc}】${i.problem}\n原文：${i.quote}` }));
  box.append(worldBtn('确定', () => ({ action: 'confirm' })));
}

async function loadWorldPending() {
  const id = novelId;
  const p = await api('GET', `/novels/${id}/worldbuild/pending`);
  if (id === novelId) renderWorld(p);
}

$('world-go').addEventListener('click', (ev) =>
  run(ev.target, async () => {
    const id = novelId;
    const r = await api('POST', `/novels/${id}/worldbuild/start`, { mode: $('world-mode').value, idea: $('world-idea').value });
    if (id !== novelId) return;
    renderWorld(r);
    await loadDocs();
  })
);

// ---------- 生成与审阅章节 ----------
// pending：服务器上等待审阅的那一章（暂停时返回的内容），null 表示没有。审阅区只是它的展示。
let pending = null;

function renderReview(p) {
  pending = p;
  $("review").hidden = !p;
  if (!p) {
    for (const id of ["review-title", "draft"]) $(id).replaceChildren();
    return;
  }
  $("review-title").textContent = `${p.draft.title}${p.revision ? `（第 ${p.revision} 次重写）` : ""}`;
  $("draft").textContent = p.draft.body;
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
    say("正在写作，需要一两分钟……", true);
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

$("approve").addEventListener("click", () => submitReview({ action: "approve" }, "正在保存……"));
$("revise").addEventListener("click", () => {
  const feedback = $("feedback").value.trim();
  if (!feedback) return say("请先写下修改意见。");
  submitReview({ action: "revise", feedback }, "正在按意见重写，需要一两分钟……");
});
$("discard").addEventListener("click", () => submitReview({ action: "discard" }, "正在放弃……"));
// ---------- 标签页 ----------
$("tabs").addEventListener("click", (ev) => {
  const tab = ev.target.dataset.tab;
  if (!tab) return;
  for (const b of $("tabs").children) b.classList.toggle("active", b.dataset.tab === tab);
  for (const sec of document.querySelectorAll("main > section")) sec.hidden = sec.id !== "tab-" + tab;
});

loadList().catch((e) => say(e.message));
