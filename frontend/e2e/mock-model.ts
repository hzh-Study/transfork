import { createServer, type IncomingMessage, type ServerResponse } from 'node:http'

/**
 * 可控 OpenAI 兼容模型服务的共享样板（评审整改：14 个 spec 各自复制的
 * createServer 生命周期收敛到这里）。此处只收敛各 spec 完全同形的部分：
 * 请求体聚合 → 交给 spec 自己的 handler → listen(0) 随机端口 → baseUrl/close。
 * 失败注入、流式内容、请求捕获等 handler 差异保留在各 spec 内，不做泛化。
 */

export type ControlledModelServer = {
  baseUrl: string
  close: () => Promise<void>
}

export type ControlledModelHandler = (
  request: IncomingMessage,
  response: ServerResponse,
  rawBody: string,
) => void

/**
 * 启动可控模型服务并返回 baseUrl/close。
 * @param errorMessage listen 失败时的报错文案（各 spec 原文案不同，原样保留）。
 */
export async function startControlledModelServer(
  handler: ControlledModelHandler,
  errorMessage = '无法启动可控模型服务',
): Promise<ControlledModelServer> {
  const server = createServer((request, response) => {
    const chunks: Buffer[] = []
    request.on('data', (chunk: Buffer) => chunks.push(chunk))
    request.on('end', () => {
      handler(request, response, Buffer.concat(chunks).toString('utf8'))
    })
  })
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve))
  const address = server.address()
  if (!address || typeof address === 'string') throw new Error(errorMessage)
  return {
    baseUrl: `http://127.0.0.1:${address.port}/v1`,
    close: () =>
      new Promise<void>((resolve, reject) => server.close((error) => (error ? reject(error) : resolve()))),
  }
}

/** OpenAI 非流式补全 JSON 信封（各桩同形，仅 id/model/content 字面量不同）。 */
export function openAiCompletionJson(options: { id: string; content: string; model?: string }): string {
  return JSON.stringify({
    id: options.id,
    object: 'chat.completion',
    created: 1,
    model: options.model ?? 'controlled-model',
    choices: [
      {
        index: 0,
        message: { role: 'assistant', content: options.content },
        finish_reason: 'stop',
      },
    ],
  })
}

/**
 * 流式 SSE 补全：data 分片 + [DONE]（各桩同形）。
 * @param parts 分片数（各 spec 原分片粒度不同：多为 6，job-documents 为 3）。
 */
export function writeSseCompletion(response: ServerResponse, content: string, parts = 6): void {
  response.setHeader('Content-Type', 'text/event-stream')
  response.setHeader('Cache-Control', 'no-cache')
  const step = Math.max(1, Math.floor(content.length / parts))
  for (let index = 0; index < content.length; index += step) {
    const chunk = JSON.stringify({ choices: [{ delta: { content: content.slice(index, index + step) } }] })
    response.write(`data: ${chunk}\n\n`)
  }
  response.write('data: [DONE]\n\n')
  response.end()
}
