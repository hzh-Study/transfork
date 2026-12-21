/**
 * 传输层卡死防御（工单 01 round-3）。
 *
 * 实测：deletion-impact 端点服务端 9ms 完成、mock 处理器同步必回包，
 * 但多 agent 本机负载下出现过「请求已发出、vite/浏览器链路瞬时卡住、
 * promise 永不 settle」的窗口（主仓日志：点击前后同链路请求全部正常，
 * 仅该请求零到达）。对这类卡死，等待本身救不回来——必须判定超时后重新发。
 *
 * 语义：前 N-1 次尝试与 stallMs 计时赛跑，超时/网络错误即重发；
 * **最后一次尝试不再与计时器赛跑**——round-6 主仓证据显示，宿主暂停
 * （Defender/目录扫描）下请求会在第12s仍处于 in-flight、13s 即成功，
 * 赛跑式丢弃会把「即将成功」判成失败（:91 快照：stall-retry 耗尽告警）。
 * 末次改由调用方断言超时（toast15s）与测试墙兜底，仍是有界等待。
 * HTTP 层错误（如404）快速重试后原样抛出，由调用方按既有错误分支处理。
 */
export async function withStallRetry<T>(
  operation: () => Promise<T>,
  options: { attempts?: number; stallMs?: number } = {},
): Promise<T> {
  const attempts = options.attempts ?? 3
  const stallMs = options.stallMs ?? 4000
  let lastError: unknown = new Error('请求未执行')
  for (let attempt = 0; attempt < attempts; attempt += 1) {
    const isFinal = attempt === attempts - 1
    try {
      if (isFinal) return await operation()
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
