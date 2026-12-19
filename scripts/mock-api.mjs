import http from 'node:http'

let resume = null
let configs = []
let optimizationRecords = []
let diagnosisRecords = []
let tasks = []
let nextId = 1

const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://localhost')
  const path = url.pathname
  const method = req.method

  let body = ''
  req.on('data', (c) => { body += c })
  req.on('end', () => {
    res.setHeader('Content-Type', 'application/json')

    // Resume
    if (path === '/api/resume/current' && method === 'GET') {
      res.end(JSON.stringify({ resume }))
    } else if (path === '/api/resume/current' && method === 'PUT') {
      const data = JSON.parse(body)
      resume = { rawText: data.raw_text, sections: [], unrecognizedSegments: [], parseStatus: 'parsed', parseError: null, rawRevision: 1, structureRevision: 1, parsedFromRawRevision: 1, isStale: false }
      res.end(JSON.stringify({ resume }))
    } else if (path === '/api/resume/current/parse' && method === 'POST') {
      res.end(JSON.stringify({ resume }))
    } else if (path === '/api/resume/current/parse-preview' && method === 'POST') {
      const data = JSON.parse(body)
      res.end(JSON.stringify({ resume: { rawText: data.raw_text, sections: [], unrecognizedSegments: [], parseStatus: 'parsed', rawRevision: 1, structureRevision: 1, parsedFromRawRevision: 1, isStale: false } }))
    } else if (path === '/api/resume/current/replace' && method === 'PUT') {
      res.end(JSON.stringify({ resume }))
    } else if (path === '/api/resume/current/source' && method === 'PUT') {
      res.end(JSON.stringify({ resume }))
    } else if (path === '/api/resume/current' && method === 'DELETE') {
      resume = null
      res.end(JSON.stringify({ deleted: true }))
    }
    // Model configs
    else if (path === '/api/model-configs' && method === 'GET') {
      res.end(JSON.stringify({ configs }))
    } else if (path === '/api/model-configs' && method === 'POST') {
      const data = JSON.parse(body)
      const config = { id: nextId++, name: data.name, base_url: data.base_url, model_name: data.model_name, api_key_masked: '••••••••', has_api_key: true, is_selected: configs.length === 0, config_revision: 1, consented_base_url: null }
      configs.push(config)
      res.end(JSON.stringify({ config }))
    } else if (path.match(/^\/api\/model-configs\/\d+$/) && method === 'PUT') {
      const id = parseInt(path.split('/')[3])
      const idx = configs.findIndex((c) => c.id === id)
      if (idx >= 0) { Object.assign(configs[idx], JSON.parse(body), { api_key_masked: '••••••••', has_api_key: true }); res.end(JSON.stringify({ config: configs[idx] })) }
      else { res.statusCode = 404; res.end(JSON.stringify({ detail: 'not found' })) }
    } else if (path.match(/^\/api\/model-configs\/\d+\/select$/) && method === 'POST') {
      const id = parseInt(path.split('/')[3])
      configs.forEach((c) => { c.is_selected = c.id === id })
      res.end(JSON.stringify({ config: configs.find((c) => c.id === id) }))
    } else if (path.match(/^\/api\/model-configs\/\d+\/api-key$/) && method === 'DELETE') {
      const id = parseInt(path.split('/')[3])
      const idx = configs.findIndex((c) => c.id === id)
      if (idx >= 0) { configs[idx].api_key_masked = ''; configs[idx].has_api_key = false; res.end(JSON.stringify({ config: configs[idx] })) }
      else { res.statusCode = 404; res.end(JSON.stringify({ detail: 'not found' })) }
    } else if (path.match(/^\/api\/model-configs\/\d+$/) && method === 'DELETE') {
      const id = parseInt(path.split('/')[3])
      configs = configs.filter((c) => c.id !== id)
      res.end(JSON.stringify({ deleted: true }))
    } else if (path.match(/^\/api\/model-configs\/\d+\/confirm-resume-outbound$/) && method === 'POST') {
      const id = parseInt(path.split('/')[3])
      const idx = configs.findIndex((c) => c.id === id)
      if (idx >= 0) { configs[idx].consented_base_url = configs[idx].base_url; res.end(JSON.stringify({ config: configs[idx] })) }
      else { res.statusCode = 404; res.end(JSON.stringify({ detail: 'not found' })) }
    } else if (path.match(/^\/api\/model-configs\/\d+\/test-connection$/) && method === 'POST') {
      res.end(JSON.stringify({ success: true, category: '连接成功', technical_detail: null }))
    }
    // Results
    else if (path === '/api/results' && method === 'GET') {
      const records = [
        ...optimizationRecords.map((r) => ({ id: r.id, task_id: r.task_id, type: r.type, title: r.title, created_at: r.created_at, raw_revision: r.raw_revision, structure_revision: r.structure_revision, scope: r.scope })),
        ...diagnosisRecords.map((r) => ({ id: r.id, task_id: r.task_id, type: r.type, title: r.title, created_at: r.created_at, raw_revision: r.raw_revision, structure_revision: r.structure_revision, scope: r.scope })),
      ].sort((a, b) => b.created_at.localeCompare(a.created_at))
      res.end(JSON.stringify({ records }))
    } else if (path.match(/^\/api\/optimization-records$/) && method === 'GET') {
      res.end(JSON.stringify({ records: optimizationRecords }))
    } else if (path.match(/^\/api\/optimization-records\/[^/]+$/) && method === 'GET') {
      const id = path.split('/')[3]
      const rec = optimizationRecords.find((r) => r.id === id)
      if (rec) res.end(JSON.stringify({ record: rec }))
      else { res.statusCode = 404; res.end(JSON.stringify({ detail: 'not found' })) }
    } else if (path.match(/^\/api\/optimization-records\/[^/]+$/) && method === 'DELETE') {
      const id = path.split('/')[3]
      optimizationRecords = optimizationRecords.filter((r) => r.id !== id)
      res.end(JSON.stringify({ deleted: true }))
    } else if (path.match(/^\/api\/diagnosis-records$/) && method === 'GET') {
      res.end(JSON.stringify({ records: diagnosisRecords }))
    } else if (path.match(/^\/api\/diagnosis-records\/[^/]+$/) && method === 'GET') {
      const id = path.split('/')[3]
      const rec = diagnosisRecords.find((r) => r.id === id)
      if (rec) res.end(JSON.stringify({ record: rec }))
      else { res.statusCode = 404; res.end(JSON.stringify({ detail: 'not found' })) }
    } else if (path.match(/^\/api\/diagnosis-records\/[^/]+$/) && method === 'DELETE') {
      const id = path.split('/')[3]
      diagnosisRecords = diagnosisRecords.filter((r) => r.id !== id)
      res.end(JSON.stringify({ deleted: true }))
    }
    // Tasks
    else if (path.match(/^\/api\/optimization-tasks$/) && method === 'POST') {
      const data = JSON.parse(body)
      const task = { task_id: `task-${nextId++}`, status: 'created', input_snapshot: data, service: 'mock://model', config_revision: 1 }
      tasks.push(task)
      res.end(JSON.stringify(task))
    } else if (path.match(/^\/api\/optimization-tasks\/[^/]+\/start$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      if (task) { task.status = 'succeeded'; task.output = '优化后的文本' }
      res.end(JSON.stringify({ task_id: taskId, status: 'running' }))
    } else if (path.match(/^\/api\/optimization-tasks\/[^/]+\/events$/) && method === 'GET') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      res.setHeader('Content-Type', 'text/event-stream')
      res.end(`event: status\ndata: ${JSON.stringify({ task_id: taskId, status: task?.status ?? 'failed', output: task?.output ?? null, error_category: null })}\n\n`)
    } else if (path.match(/^\/api\/optimization-tasks\/[^/]+\/cancel$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      if (task) task.status = 'cancelled'
      res.end(JSON.stringify({ task_id: taskId, status: task?.status ?? 'cancelled' }))
    }
    // Diagnosis tasks
    else if (path.match(/^\/api\/diagnosis-preview$/) && method === 'POST') {
      res.end(JSON.stringify({ input_snapshot: {}, service: 'mock://model', config_id: 1, config_revision: 1, raw_revision: 1, structure_revision: 1 }))
    } else if (path.match(/^\/api\/diagnosis-tasks$/) && method === 'POST') {
      const task = { task_id: `diag-${nextId++}`, status: 'created', input_snapshot: {}, service: 'mock://model', config_revision: 1 }
      tasks.push(task)
      res.end(JSON.stringify(task))
    } else if (path.match(/^\/api\/optimization-tasks\/[^/]+\/retry$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const previous = tasks.find((t) => t.task_id === taskId)
      if (!previous) { res.statusCode = 404; res.end(JSON.stringify({ detail: '找不到可重试的优化任务。' })) }
      else if (previous.status !== 'failed') { res.statusCode = 409; res.end(JSON.stringify({ detail: '只有失败的优化任务可以重试。' })) }
      else {
        const config = configs.find((c) => c.is_selected)
        if (!config) { res.statusCode = 409; res.end(JSON.stringify({ detail: '请先选择模型配置后再重试优化。' })) }
        else if (!config.has_api_key) { res.statusCode = 409; res.end(JSON.stringify({ detail: '当前模型配置尚未设置 API Key，请补充密钥后再重试。' })) }
        else if (config.consented_base_url !== config.base_url) { res.statusCode = 409; res.end(JSON.stringify({ detail: '当前模型服务地址尚未确认简历外发，请重新预览并确认后再重试。' })) }
        else {
          const task = { task_id: `task-${nextId++}`, status: 'created', input_snapshot: previous.input_snapshot, service: config.base_url, config_revision: config.config_revision, retried_from: taskId }
          tasks.push(task)
          res.end(JSON.stringify(task))
        }
      }
    } else if (path.match(/^\/api\/diagnosis-tasks\/[^/]+\/start$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      if (task) { task.status = 'succeeded'; task.record = { id: `rec-${nextId++}`, type: 'resume_diagnosis', title: '全文诊断', raw_revision: 1, structure_revision: 1, input_snapshot: {}, diagnosis: { dimensions: [{ key: 'structure_completeness', name: '结构完整性', score: 80, status: 'scored', evidence: ['模块齐全'], basis: '可观察' }, { key: 'quantified_content', name: '内容量化程度', score: 70, status: 'scored', evidence: ['有数字'], basis: '可观察' }, { key: 'professional_language', name: '语言专业性', score: 85, status: 'scored', evidence: ['语言专业'], basis: '可观察' }], overall_score: 78, issues: [], disclaimer: '辅助判断' }, config_revision: 1 } }
      res.end(JSON.stringify({ task_id: taskId, status: 'running' }))
    } else if (path.match(/^\/api\/diagnosis-tasks\/[^/]+\/events$/) && method === 'GET') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      res.setHeader('Content-Type', 'text/event-stream')
      res.end(`event: status\ndata: ${JSON.stringify({ task_id: taskId, status: task?.status ?? 'failed', record: task?.record ?? null, error_category: null })}\n\n`)
    } else if (path.match(/^\/api\/diagnosis-tasks\/[^/]+\/retry$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const previous = tasks.find((t) => t.task_id === taskId)
      if (!previous) { res.statusCode = 404; res.end(JSON.stringify({ detail: '找不到可重试的诊断任务。' })) }
      else if (previous.status !== 'failed') { res.statusCode = 409; res.end(JSON.stringify({ detail: '只有失败的诊断任务可以重试。' })) }
      else {
        const config = configs.find((c) => c.is_selected)
        if (!config) { res.statusCode = 409; res.end(JSON.stringify({ detail: '请先选择模型配置后再重试诊断。' })) }
        else if (!config.has_api_key) { res.statusCode = 409; res.end(JSON.stringify({ detail: '当前模型配置尚未设置 API Key，请补充密钥后再重试。' })) }
        else if (config.consented_base_url !== config.base_url) { res.statusCode = 409; res.end(JSON.stringify({ detail: '当前模型服务地址尚未确认简历外发，请重新预览并确认后再重试。' })) }
        else {
          const task = { task_id: `diag-${nextId++}`, status: 'created', input_snapshot: previous.input_snapshot ?? {}, service: config.base_url, config_revision: config.config_revision, retried_from: taskId }
          tasks.push(task)
          res.end(JSON.stringify(task))
        }
      }
    } else if (path.match(/^\/api\/diagnosis-tasks\/[^/]+\/cancel$/) && method === 'POST') {
      res.end(JSON.stringify({ task_id: path.split('/')[3], status: 'cancelled' }))
    }
    // Clear all
    else if (path === '/api/clear-all' && method === 'DELETE') {
      resume = null; configs = []; optimizationRecords = []; diagnosisRecords = []; tasks = []
      res.end(JSON.stringify({ deleted: true, cancelled_running_tasks: 0 }))
    }
    // Health
    else if (path === '/api/health') {
      res.end(JSON.stringify({ status: 'ok' }))
    }
    else {
      res.statusCode = 404
      res.end(JSON.stringify({ detail: 'Not found' }))
    }
  })
})

server.listen(18080, '127.0.0.1', () => {
  console.log('Mock API server running on http://127.0.0.1:18080')
})
