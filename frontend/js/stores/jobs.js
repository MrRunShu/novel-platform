import { onBeforeUnmount, reactive, watch } from "vue";
import { api } from "../api.js";

// 一本书的后台活（写章、分章……）：先读一次现状，再听这本书的事件流，页面上的进度都从这里取。
// 活在后台跑，和页面开没开着无关：离开页面照样写，回来读现状就接上了。真相在后端的库里，这里只是它的一份镜像。
//   jobs[id]：活的整行 {id, owner_id, kind, label, state, step, detail, error, rev}
//     state：running 在干 / waiting 停着等作者回答（detail.question）/ done 做完 / stopped 停了 / failed 出错 / interrupted 上次软件关掉时没干完
//   live[id]：这件活正在逐字输出的东西 {chapter_id, title, text}
// 事件（一本书一条连接，浏览器断线会自己重连并从断的地方接着收）：
//   job 整行换新（带 gone 的是这一行没了）；live 换掉几样；token 接在正文后面；reset 接不上了，重新读现状。
export const jobsState = reactive({ novelId: null, jobs: {}, live: {} });

const RETRY_MS = 3000; // 连接被服务器关掉（不是断线）后隔多久重来
let source = null;
let users = 0;
let epoch = 0; // 换书、关掉之后，旧请求和旧连接的结果不能再写进来
let retryTimer = null;

const base = (novelId) => `/novels/${encodeURIComponent(novelId)}`;

function putJob(row) {
  if (row.gone) {
    delete jobsState.jobs[row.id];
    delete jobsState.live[row.id];
    return;
  }
  const old = jobsState.jobs[row.id];
  if (old && old.rev > row.rev) return; // 晚到的旧消息
  jobsState.jobs[row.id] = row;
  // 同一张卡只留最近一件：新的活开始时，后端已经把上一件的记录清掉了
  for (const other of Object.values(jobsState.jobs)) {
    if (other.owner_id === row.owner_id && other.id !== row.id && row.state === "running") {
      delete jobsState.jobs[other.id];
      delete jobsState.live[other.id];
    }
  }
}

const liveOfId = (id) => (jobsState.live[id] ??= { title: "", text: "" });

const HANDLERS = {
  job: (data) => putJob(data),
  live: ({ job_id, ...fields }) => Object.assign(liveOfId(job_id), fields),
  token: ({ job_id, text }) => (liveOfId(job_id).text += text),
  reset: () => sync(),
};

function close() {
  clearTimeout(retryTimer);
  source?.close();
  source = retryTimer = null;
}

async function sync() {
  const mine = ++epoch;
  const novelId = jobsState.novelId;
  close();
  let snapshot;
  try {
    snapshot = await api("GET", base(novelId) + "/jobs");
  } catch {
    if (mine === epoch) retryTimer = setTimeout(sync, RETRY_MS);
    return;
  }
  if (mine !== epoch) return;
  jobsState.jobs = Object.fromEntries(snapshot.jobs.map(({ live, ...row }) => [row.id, row]));
  jobsState.live = Object.fromEntries(snapshot.jobs.filter((j) => j.live).map((j) => [j.id, { title: "", text: "", ...j.live }]));
  source = new EventSource(`/api${base(novelId)}/events?after=${encodeURIComponent(snapshot.cursor)}`);
  for (const [name, handle] of Object.entries(HANDLERS)) {
    source.addEventListener(name, (e) => mine === epoch && handle(JSON.parse(e.data)));
  }
  // 断线时浏览器自己重连（readyState 是 CONNECTING）；被服务器明确关掉（CLOSED，比如它重启了）就从读现状重来
  source.onerror = () => {
    if (mine === epoch && source?.readyState === EventSource.CLOSED) retryTimer = setTimeout(sync, RETRY_MS);
  };
}

function open(novelId) {
  users++;
  if (jobsState.novelId !== novelId) {
    Object.assign(jobsState, { novelId, jobs: {}, live: {} });
    sync();
  }
}

function release() {
  if (--users > 0) return;
  epoch++;
  close();
  Object.assign(jobsState, { novelId: null, jobs: {}, live: {} });
}

// 页面里调：这个页面开着的时候一直听 novelId() 这本书的活；换书跟着换，离开页面就不听了（活照样在后台跑）
export function useBookJobs(novelId) {
  let held = false;
  const stop = watch(
    novelId,
    (id) => {
      if (held) release();
      held = Boolean(id);
      if (held) open(id);
    },
    { immediate: true },
  );
  onBeforeUnmount(() => {
    stop();
    if (held) release();
  });
}

// 这张卡最近的一件活（kind 给了就只认那一种）；没有是 null
export function cardJob(cardId, kind) {
  return Object.values(jobsState.jobs).find((j) => j.owner_id === cardId && (!kind || j.kind === kind)) ?? null;
}

export const liveOf = (job) => (job && jobsState.live[job.id]) || null;

// 开始写章：items 是按顺序要写的章 [{mode, chapter_id, idea}]，rest 为真是写完它们后接着把这张卡没写的章都写完。
// 请求不合法、这张卡正有别的活会抛 ApiError（带后端的中文说明）
export const startWrite = (novelId, cardId, items, rest = false) => post(novelId, `/cards/${encodeURIComponent(cardId)}/chapters/write`, { items, rest });

// 接着一件没写完的活（停了、出错、中断）：接着写、重写还是只补更新由后端定
export const resumeJob = (novelId, jobId) => post(novelId, `/jobs/${encodeURIComponent(jobId)}/resume`);

async function post(novelId, path, body) {
  const { job } = await api("POST", base(novelId) + path, body);
  if (jobsState.novelId === novelId) putJob(job);
  return job;
}

// 点"停止"：后端收尾（把写到一半的存下）后，事件流里会收到这件活最后的样子
export const stopJob = (novelId, jobId) => api("POST", `${base(novelId)}/jobs/${encodeURIComponent(jobId)}/stop`).catch(() => {});

// 不再留着一件已经结束的活的结果（出错、中断的提示点了"放弃本次"）
export const dismissJob = (novelId, jobId) => api("DELETE", `${base(novelId)}/jobs/${encodeURIComponent(jobId)}`).catch(() => {});
