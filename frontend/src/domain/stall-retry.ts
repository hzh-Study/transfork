/**
 * 传输层卡死防御（工单 01 round-3）。
 *
 * 实测：deletion-impact 端点服务端 9ms 完成、mock 处理器同步必回包，
 * 但多 agent 本机负载下出现过「请求已发出、vite/浏览器链路瞬时卡住、
 * promise 永不 settle」的窗口（主仓日志：点击前后同链路请求全部正常，
 * 仅该请求零到达）。对这类卡死，等待本身救不回来——必须判定超时后重新发。
 *
 * 语义：每次尝试与 stallMs 计时赛跑；超时/网络错误视为一次失败并重发，
 * HTTP 层错误（如 404）同样快速重试后原样抛出，由调用方按既有错误分支处理。
 */
export async function withStallRetry<T>(
  operation: () => Promise<T>,
  options: { attempts?: number; stallMs?: number } = {},
): Promise<T> {
  const attempts = options.attempts ?? 3
  const stallMs = options.stallMs ?? 4000
  let lastError: unknown = new Error('请求未执行')
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    try {
      return await Promise.race([
        operation(),
        new Promise<never>((_, reject) => {
          setTimeout(() => reject(new Error('请求长时间无响应，请重试。')), stallMs)
        }),
      ])
    } catch (cause) {
      lastError = cause
    }
  }
  throw lastError
}
