import { computed, nextTick, shallowReactive } from "vue";
import { api, apiUrl, isOwnChange } from "../api.js";
import { listen } from "./events.js";
import { resource } from "./resource.js";
import { toLine, toTree, withJobs } from "./shapes.js";

const CALM = 200; // 毫秒：事件一个接一个来时，最多隔这么久重读一次

/**
 * 打开着的一本书：读到的各样东西、正在干的活、怎么改它。换一本书就 close() 掉、另开一个，
 * 晚到的回复只会写进原来那一个里。
 *   meta tree world opening overview toc lines   各是一个 resource（见 resource.js）；页面 use() 了的，书一变就重读
 *   card(id) chapter(id)                    一张故事卡的四份、一章的两份，也是 resource
 *   story                                   侧栏那棵树，带着谁在跑、几件待处理
 *   jobOf(拥有者 id)                        占着它的、或它最近一次的活；拥有者是故事卡，或书自己（开书、融合）
 *   live                                    写章逐字出来的 { 活的 id: { chapter_id, title, text } }
 *   link.lost                               和后台断开了
 *   get(路径)  change(方法, 路径, 内容)       后者等页面上的东西都重读过才算完；能撤的改动会告诉 changed(改动的 id)，
 *                                           quiet 不告诉；done 是存好以后、重读以前要做的（例：东西删了，先离开它那一页）
 */
export function openBook(id, { changed }) {
  const at = (path) => `/novels/${id}${path}`;
  const get = (path) => api("GET", at(path));
  const jobs = shallowReactive({});
  const live = shallowReactive({});
  const link = shallowReactive({ lost: false });
  const all = [];
  let closed = false;
  let stopListening = () => {};

  const part = (read) => {
    const made = resource(read);
    all.push(made);
    return made;
  };
  const keyed = (read) => {
    const made = new Map();
    return (key) => made.get(key) || made.set(key, part(() => read(key))).get(key);
  };

  const refresh = async () => {
    await Promise.all(all.filter((r) => r.users).map((r) => r.load()));
    await nextTick(); // 新数据进了页面才算完
  };
  // 活的进展和它改出来的内容要一起变（不然活做完了，新写的步还没到）：重读完才换上
  const news = new Map(); // 拥有者 id → 事件里来的、还没换上的活
  function settle(job) {
    const old = jobs[job.owner_id];
    if (old?.id === job.id && old.rev > job.rev) return; // 晚到的旧消息
    if (job.gone) delete jobs[job.owner_id];
    else jobs[job.owner_id] = job;
    if (job.state !== "running") delete live[job.id];
  }
  // 后台的活、别的窗口改了书：连着来的合成一次
  let due = false;
  let busy = false;
  async function refreshSoon() {
    due = true;
    if (busy) return;
    busy = true;
    while (due && !closed) {
      due = false;
      const came = [...news.values()];
      news.clear();
      await refresh();
      came.forEach(settle);
      await new Promise((done) => setTimeout(done, CALM));
    }
    busy = false;
  }

  async function change(method, path, body, { quiet = false, done = null } = {}) {
    const made = await api(method, at(path), body);
    if (done) {
      await done();
      await nextTick();
    }
    await refresh();
    if (made.job) settle(made.job);
    if (made.change_id && !quiet) changed(made.change_id);
    return made;
  }

  // ---- 后台的活 ----

  function onJob(job) {
    news.set(job.owner_id, job);
    refreshSoon();
  }
  // 逐字来得很密：攒着，一帧画一次
  const pending = new Map();
  function onToken({ job_id: jobId, text }) {
    if (!pending.size) {
      requestAnimationFrame(() => {
        for (const [key, more] of pending) live[key] = { ...live[key], text: (live[key]?.text || "") + more };
        pending.clear();
      });
    }
    pending.set(jobId, (pending.get(jobId) || "") + text);
  }
  async function readJobs() {
    const now = await get("/jobs");
    if (closed) return now;
    for (const key of Object.keys(jobs)) delete jobs[key];
    for (const key of Object.keys(live)) delete live[key];
    pending.clear();
    news.clear();
    for (const { live: text, ...job } of now.jobs) {
      jobs[job.owner_id] = job;
      if (text) live[job.id] = text;
    }
    return now;
  }
  const again = () => readJobs().then(refreshSoon, () => {});
  async function connect() {
    const { cursor } = await readJobs();
    if (closed) return;
    stopListening = listen(apiUrl(at("/events")), cursor, {
      job: onJob,
      token: onToken,
      live: ({ job_id: jobId, ...more }) => {
        pending.delete(jobId);
        live[jobId] = { ...live[jobId], ...more };
      },
      changed: ({ by }) => isOwnChange(by) || refreshSoon(),
      reset: again,
      lost: () => (link.lost = true),
      back: () => {
        link.lost = false;
        refreshSoon();
      },
    });
  }

  const tree = part(() => get("/shelf").then(toTree));
  return {
    id,
    tree,
    link,
    live,
    get,
    change,
    connect,
    meta: part(() => get("")),
    world: part(() => get("/world")),
    opening: part(() => get("/opening")),
    overview: part(() => get("/overview")),
    toc: part(() => get("/toc")),
    lines: part(async () => (await get("/lines")).filter((l) => !l.state).map(toLine)),
    card: keyed(async (cardId) => {
      const url = `/cards/${cardId}`;
      const [card, route, push, plan] = await Promise.all([url, `${url}/route`, `${url}/push`, `${url}/chapter-plan`].map(get));
      return { card, route, push, plan };
    }),
    chapter: keyed(async (chapterId) => {
      const [chapter, material] = await Promise.all([`/chapters/${chapterId}`, `/chapters/${chapterId}/material`].map(get));
      return { chapter, material };
    }),
    story: computed(() => tree.data && withJobs(tree.data, (owner) => jobs[owner])),
    jobOf: (owner) => jobs[owner] || null,
    close() {
      closed = true;
      stopListening();
    },
  };
}
