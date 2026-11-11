/** 原生 fetch + ReadableStream 解析结构化 SSE 流，按 `event:` / `data:` 行协议解析。
 * 不依赖浏览器原生 EventSource（因为需要 POST body），自行实现增量解析器。 */

export interface SSEEvent {
  event: string;
  data: any;
}

export async function* parseSSEStream(response: Response): AsyncGenerator<SSEEvent> {
  const reader = response.body?.getReader();
  if (!reader) return;
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });

    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() || "";

    for (const block of blocks) {
      let eventName = "message";
      let dataLine = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event:")) eventName = line.slice(6).trim();
        else if (line.startsWith("data:")) dataLine += line.slice(5).trim();
      }
      if (!dataLine) continue;
      try {
        yield { event: eventName, data: JSON.parse(dataLine) };
      } catch {
        yield { event: eventName, data: dataLine };
      }
    }
  }
}

export async function postSSE(url: string, body: any): Promise<Response> {
  const token = typeof window !== "undefined" ? window.localStorage.getItem("equitymind_token") || "" : "";
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers["Authorization"] = `Bearer ${token}`;
  return fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify(body),
  });
}
