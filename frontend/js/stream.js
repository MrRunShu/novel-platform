import { fetchEventSource } from "@microsoft/fetch-event-source";
import { requestHeaders, toApiError } from "./api.js";

// onEvent 收到 {event, data}，data 已解析成 JSON。
// 必须 openWhenHidden：默认切到别的标签页会断开再重连，重连会再发一次 POST，写章就重复启动了。
// onerror 里 throw 同理：库默认遇错自动重试，这里一律不重试，由调用方决定。
export function streamPost(path, body, { onEvent, signal } = {}) {
  return fetchEventSource("/api" + path, {
    method: "POST",
    headers: requestHeaders(path, body ?? {}),
    body: JSON.stringify(body ?? {}),
    signal,
    openWhenHidden: true,
    // 开流前的拒绝（400/404）是普通 JSON 错误体：转成 ApiError，调用方才拿得到后端的中文说明
    async onopen(res) {
      if (res.ok && res.headers.get("content-type")?.startsWith("text/event-stream")) return;
      throw toApiError(res.status, await res.json().catch(() => ({})));
    },
    onmessage(msg) {
      if (msg.data) onEvent?.({ event: msg.event, data: JSON.parse(msg.data) });
    },
    onerror(err) {
      throw err;
    },
  });
}
