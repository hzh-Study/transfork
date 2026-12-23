import http from 'node:http'

// 简历版本（V1）：每版本持有自己的内容；selected 版本服务 /api/resume/current
let versions = []
let versionSeq = 1
let configs = []
let optimizationRecords = []
let diagnosisRecords = []
let matchingRecords = []
let targetedRecords = []
let tasks = []
let jobTargets = []
let nextId = 1

const JOB_CATEGORIES = ['通用', '前端开发', '后端开发', '产品经理', '运营', '设计', '市场', '人事行政']

function nowStamp() {
  // 单调递增的时间戳，保证按 updated_at 倒序稳定
  return new Date(Date.now() + versionSeq).toISOString()
}

function selectedVersion() {
  return versions.find((v) => v.is_selected) ?? null
}

function stripVersion(v) {
  return {
    id: v.id,
    name: v.name,
    job_category: v.job_category,
    target_role: v.target_role,
    industry: v.industry,
    company: v.company,
    is_selected: v.is_selected,
    is_blank: !v.content,
    is_stale: false,
    created_at: v.created_at,
    updated_at: v.updated_at,
  }
}

function selectOnly(id) {
  versions.forEach((v) => { v.is_selected = v.id === id })
}

function makeVersion({ name, content = null, source = null }) {
  const stamp = nowStamp()
  versionSeq += 1
  return {
    id: versionSeq,
    name,
    job_category: source?.job_category ?? null,
    target_role: source?.target_role ?? null,
    industry: source?.industry ?? null,
    company: source?.company ?? null,
    is_selected: false,
    content,
    created_at: stamp,
    updated_at: stamp,
  }
}

function touch(v) {
  versionSeq += 1
  v.updated_at = nowStamp()
}

// Job targets (V1 工单 07)
function firstNonemptyLine(jd) {
  for (const line of String(jd).split('\n')) {
    const stripped = line.trim()
    if (stripped) return stripped
  }
  return ''
}

function stripTarget(t) {
  return { id: t.id, resume_id: t.resume_id, position_name: t.position_name, jd: t.jd, company: t.company, created_at: t.created_at, updated_at: t.updated_at }
}

function makeTarget(resumeId, { jd, position_name = '', company = null }) {
  const name = String(position_name ?? '').trim() || firstNonemptyLine(jd).slice(0, 200)
  const stamp = nowStamp()
  return { id: nextId++, resume_id: resumeId, position_name: name, jd, company: company ? String(company).trim() : null, created_at: stamp, updated_at: stamp }
}

function resumeResponse() {
  const selected = selectedVersion()
  return { resume: selected?.content ?? null }
}

// retry 路由共享的 404/409 校验链：任务 → 失败状态 → 选定配置 → 密钥 → 外发确认
function retryFailedTask(res, previous, { notFoundDetail, notFailedDetail, noConfigDetail, newTaskId, inputSnapshot, retriedFrom }) {
  if (!previous) { res.statusCode = 404; res.end(JSON.stringify({ detail: notFoundDetail })) }
  else if (previous.status !== 'failed') { res.statusCode = 409; res.end(JSON.stringify({ detail: notFailedDetail })) }
  else {
    const config = configs.find((c) => c.is_selected)
    if (!config) { res.statusCode = 409; res.end(JSON.stringify({ detail: noConfigDetail })) }
    else if (!config.has_api_key) { res.statusCode = 409; res.end(JSON.stringify({ detail: '当前模型配置尚未设置 API Key，请补充密钥后再重试。' })) }
    else if (config.consented_base_url !== config.base_url) { res.statusCode = 409; res.end(JSON.stringify({ detail: '当前模型服务地址尚未确认简历外发，请重新预览并确认后再重试。' })) }
    else {
      const task = { task_id: newTaskId(), status: 'created', input_snapshot: inputSnapshot, service: config.base_url, config_revision: config.config_revision, retried_from: retriedFrom }
      tasks.push(task)
      res.end(JSON.stringify(task))
    }
  }
}

// 主仓插桩实证（final-final）：请求带 proxyReq 却永不到达本进程（心跳全程正常）
// —— Node>=19 客户端 keep-alive 复用本服务5s空闲即关的连接，Windows 上写入
// 半开 socket 静默丢失。置 keepAliveTimeout=0 → 每响应 Connection: close，
// 客户端不再池化复用，根治死连接复用。
const server = http.createServer((req, res) => {
  res.setHeader('Connection', 'close')
  const url = new URL(req.url, 'http://localhost')
  const path = url.pathname
  const method = req.method

  let body = ''
  req.on('data', (c) => { body += c })
  req.on('end', () => {
    res.setHeader('Content-Type', 'application/json')

    // Resume versions (V1)
    if (path === '/api/resume-versions' && method === 'GET') {
      const sorted = [...versions].sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id)
      const selected = selectedVersion()
      res.end(JSON.stringify({ versions: sorted.map(stripVersion), selected_id: selected ? selected.id : null }))
    } else if (path === '/api/resume-versions' && method === 'POST') {
      const data = JSON.parse(body)
      const name = String(data.name ?? '').trim()
      if (!name) { res.statusCode = 422; res.end(JSON.stringify({ detail: '版本名称不能为空' })); return }
      if (data.job_category != null && data.job_category !== '' && !JOB_CATEGORIES.includes(data.job_category)) {
        res.statusCode = 422; res.end(JSON.stringify({ detail: '岗位类别只能是七类岗位或通用。' })); return
      }
      const version = makeVersion({ name })
      version.job_category = data.job_category ?? null
      version.target_role = data.target_role ?? null
      version.industry = data.industry ?? null
      version.company = data.company ?? null
      versions.push(version)
      selectOnly(version.id)
      res.end(JSON.stringify({ version: stripVersion(version) }))
    } else if (path.match(/^\/api\/resume-versions\/\d+$/) && method === 'PUT') {
      const id = parseInt(path.split('/')[3])
      const version = versions.find((v) => v.id === id)
      if (!version) { res.statusCode = 404; res.end(JSON.stringify({ detail: '简历版本不存在。' })); return }
      const data = JSON.parse(body)
      if ('name' in data) {
        const name = String(data.name ?? '').trim()
        if (!name) { res.statusCode = 422; res.end(JSON.stringify({ detail: '版本名称不能为空' })); return }
        version.name = name
      }
      if ('job_category' in data) {
        const category = data.job_category == null || data.job_category === '' ? null : String(data.job_category).trim()
        if (category != null && !JOB_CATEGORIES.includes(category)) {
          res.statusCode = 422; res.end(JSON.stringify({ detail: '岗位类别只能是七类岗位或通用。' })); return
        }
        version.job_category = category
      }
      if ('target_role' in data) version.target_role = data.target_role ? String(data.target_role).trim() : null
      if ('industry' in data) version.industry = data.industry ? String(data.industry).trim() : null
      if ('company' in data) version.company = data.company ? String(data.company).trim() : null
      touch(version)
      res.end(JSON.stringify({ version: stripVersion(version) }))
    } else if (path.match(/^\/api\/resume-versions\/\d+\/select$/) && method === 'POST') {
      const id = parseInt(path.split('/')[3])
      const version = versions.find((v) => v.id === id)
      if (!version) { res.statusCode = 404; res.end(JSON.stringify({ detail: '简历版本不存在。' })); return }
      selectOnly(id)
      res.end(JSON.stringify({ version: stripVersion(version) }))
    } else if (path.match(/^\/api\/resume-versions\/\d+\/duplicate$/) && method === 'POST') {
      const id = parseInt(path.split('/')[3])
      const source = versions.find((v) => v.id === id)
      if (!source) { res.statusCode = 404; res.end(JSON.stringify({ detail: '简历版本不存在。' })); return }
      const copy = makeVersion({ name: `${source.name} 副本`, content: source.content, source })
      versions.push(copy)
      selectOnly(copy.id)
      res.end(JSON.stringify({ version: stripVersion(copy) }))
    } else if (path.match(/^\/api\/resume-versions\/\d+\/deletion-impact$/) && method === 'GET') {
      const id = parseInt(path.split('/')[3])
      const version = versions.find((v) => v.id === id)
      if (!version) { res.statusCode = 404; res.end(JSON.stringify({ detail: '简历版本不存在。' })); return }
      const versionTasks = tasks.filter((t) => t.resume_id === id)
      res.end(JSON.stringify({
        version: stripVersion(version),
        is_last: versions.length <= 1,
        optimization_records: optimizationRecords.filter((r) => r.resume_id === id).length + targetedRecords.filter((r) => r.resume_id === id).length,
        diagnosis_records: diagnosisRecords.filter((r) => r.resume_id === id).length,
        matching_records: matchingRecords.filter((r) => r.resume_id === id).length,
        tasks: versionTasks.length,
        running_tasks: versionTasks.filter((t) => t.status === 'created' || t.status === 'running').length,
        input_snapshots: versionTasks.length,
        edit_history: 0,
      }))
    } else if (path.match(/^\/api\/resume-versions\/\d+$/) && method === 'DELETE') {
      const id = parseInt(path.split('/')[3])
      const index = versions.findIndex((v) => v.id === id)
      if (index < 0) { res.statusCode = 404; res.end(JSON.stringify({ detail: '简历版本不存在。' })); return }
      if (versions.length <= 1) { res.statusCode = 409; res.end(JSON.stringify({ detail: '至少保留一份简历版本；如需清空请使用「清空全部数据」。' })); return }
      const wasSelected = versions[index].is_selected
      tasks = tasks.filter((t) => t.resume_id !== id)
      optimizationRecords = optimizationRecords.filter((r) => r.resume_id !== id)
      targetedRecords = targetedRecords.filter((r) => r.resume_id !== id)
      diagnosisRecords = diagnosisRecords.filter((r) => r.resume_id !== id)
      matchingRecords = matchingRecords.filter((r) => r.resume_id !== id)
      jobTargets = jobTargets.filter((t) => t.resume_id !== id)
      versions.splice(index, 1)
      let selectedId = null
      if (wasSelected) {
        const remaining = [...versions].sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id)
        if (remaining[0]) { remaining[0].is_selected = true; selectedId = remaining[0].id }
      }
      res.end(JSON.stringify({ deleted: true, cancelled_running_tasks: 0, selected_id: selectedId }))
    } else if (path.match(/^\/api\/resume-versions\/\d+\/job-targets$/) && method === 'GET') {
      const id = parseInt(path.split('/')[3])
      if (!versions.find((v) => v.id === id)) { res.statusCode = 404; res.end(JSON.stringify({ detail: '简历版本不存在。' })); return }
      const sorted = jobTargets.filter((t) => t.resume_id === id).sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id)
      res.end(JSON.stringify({ targets: sorted.map(stripTarget) }))
    } else if (path.match(/^\/api\/resume-versions\/\d+\/job-targets$/) && method === 'POST') {
      const versionId = parseInt(path.split('/')[3])
      if (!versions.find((v) => v.id === versionId)) { res.statusCode = 404; res.end(JSON.stringify({ detail: '简历版本不存在。' })); return }
      const data = JSON.parse(body)
      const jd = String(data.jd ?? '')
      if (!jd.trim()) { res.statusCode = 422; res.end(JSON.stringify({ detail: 'JD 不能为空。' })); return }
      const target = makeTarget(versionId, data)
      jobTargets.push(target)
      res.end(JSON.stringify({ target: stripTarget(target) }))
    } else if (path.match(/^\/api\/job-targets\/\d+$/) && method === 'PUT') {
      const id = parseInt(path.split('/')[3])
      const target = jobTargets.find((t) => t.id === id)
      if (!target) { res.statusCode = 404; res.end(JSON.stringify({ detail: '岗位目标不存在。' })); return }
      const data = JSON.parse(body)
      if ('jd' in data) {
        const jd = String(data.jd ?? '')
        if (!jd.trim()) { res.statusCode = 422; res.end(JSON.stringify({ detail: 'JD 不能为空。' })); return }
        target.jd = jd
      }
      if ('position_name' in data) {
        const name = String(data.position_name ?? '').trim()
        target.position_name = name || firstNonemptyLine(target.jd).slice(0, 200)
      }
      if ('company' in data) target.company = data.company ? String(data.company).trim() : null
      versionSeq += 1
      target.updated_at = nowStamp()
      res.end(JSON.stringify({ target: stripTarget(target) }))
    } else if (path.match(/^\/api\/job-targets\/\d+\/deletion-impact$/) && method === 'GET') {
      const id = parseInt(path.split('/')[3])
      const target = jobTargets.find((t) => t.id === id)
      if (!target) { res.statusCode = 404; res.end(JSON.stringify({ detail: '岗位目标不存在。' })); return }
      const boundCount = matchingRecords.filter((r) => r.job_target_id === id).length
      const boundTargeted = targetedRecords.filter((r) => r.job_target_id === id).length
      const boundTasks = tasks.filter((t) => t.job_target_id === id)
      res.end(JSON.stringify({
        target: stripTarget(target),
        tasks: boundTasks.length,
        running_tasks: boundTasks.filter((t) => t.status === 'created' || t.status === 'running').length,
        bound_records: { matching_records: boundCount, optimization_records: boundTargeted },
      }))
    } else if (path.match(/^\/api\/job-targets\/\d+$/) && method === 'DELETE') {
      const id = parseInt(path.split('/')[3])
      const index = jobTargets.findIndex((t) => t.id === id)
      if (index < 0) { res.statusCode = 404; res.end(JSON.stringify({ detail: '岗位目标不存在。' })); return }
      const cancelled = tasks.filter((t) => t.job_target_id === id && (t.status === 'created' || t.status === 'running')).length
      tasks = tasks.filter((t) => t.job_target_id !== id)
      matchingRecords = matchingRecords.filter((r) => r.job_target_id !== id)
      targetedRecords = targetedRecords.filter((r) => r.job_target_id !== id)
      jobTargets.splice(index, 1)
      res.end(JSON.stringify({ deleted: true, cancelled_running_tasks: cancelled }))
    } else if (path === '/api/running-tasks' && method === 'GET') {
      const running = tasks.filter((t) => t.status === 'created' || t.status === 'running')
      res.end(JSON.stringify({
        tasks: running.map((t) => ({
          task_id: t.task_id,
          task_type: t.task_type ?? 'entry_optimization',
          status: t.status,
          resume_id: t.resume_id ?? null,
          resume_name: versions.find((v) => v.id === t.resume_id)?.name ?? null,
        })),
        count: running.length,
      }))
    }
    // Resume
    else if (path === '/api/resume/current' && method === 'GET') {
      res.end(JSON.stringify(resumeResponse()))
    } else if (path === '/api/resume/current' && method === 'PUT') {
      const data = JSON.parse(body)
      const content = { rawText: data.raw_text, sections: [], unrecognizedSegments: [], parseStatus: 'parsed', parseError: null, rawRevision: 1, structureRevision: 1, parsedFromRawRevision: 1, isStale: false }
      let selected = selectedVersion()
      if (!selected) {
        const name = String(data.version_name ?? '').trim()
        if (!name) { res.statusCode = 422; res.end(JSON.stringify({ detail: '版本名称不能为空' })); return }
        selected = makeVersion({ name, content })
        versions.push(selected)
        selectOnly(selected.id)
      } else {
        selected.content = content
        touch(selected)
      }
      res.end(JSON.stringify({ resume: content }))
    } else if (path === '/api/resume/current/parse' && method === 'POST') {
      res.end(JSON.stringify(resumeResponse()))
    } else if (path === '/api/resume/current/parse-preview' && method === 'POST') {
      const data = JSON.parse(body)
      res.end(JSON.stringify({ resume: { rawText: data.raw_text, sections: [], unrecognizedSegments: [], parseStatus: 'parsed', rawRevision: 1, structureRevision: 1, parsedFromRawRevision: 1, isStale: false } }))
    } else if (path === '/api/resume/current/replace' && method === 'PUT') {
      const data = JSON.parse(body)
      const content = { rawText: data.raw_text, sections: [], unrecognizedSegments: [], parseStatus: 'parsed', parseError: null, rawRevision: (data.raw_revision ?? 0) + 1, structureRevision: (data.structure_revision ?? 0) + 1, parsedFromRawRevision: (data.raw_revision ?? 0) + 1, isStale: false }
      let selected = selectedVersion()
      if (!selected) {
        const name = String(data.version_name ?? '').trim()
        if (!name) { res.statusCode = 422; res.end(JSON.stringify({ detail: '版本名称不能为空' })); return }
        selected = makeVersion({ name, content })
        versions.push(selected)
        selectOnly(selected.id)
      } else {
        selected.content = content
        touch(selected)
      }
      res.end(JSON.stringify({ resume: content }))
    } else if (path === '/api/resume/current/source' && method === 'PUT') {
      const selected = selectedVersion()
      if (selected?.content) { selected.content = { ...selected.content, rawText: JSON.parse(body).raw_text }; touch(selected) }
      res.end(JSON.stringify(resumeResponse()))
    } else if (path === '/api/resume/current' && method === 'DELETE') {
      const selected = selectedVersion()
      if (!selected) { res.statusCode = 404; res.end(JSON.stringify({ detail: '当前没有简历。' })); return }
      if (versions.length <= 1) { res.statusCode = 409; res.end(JSON.stringify({ detail: '至少保留一份简历版本；如需清空请使用「清空全部数据」。' })); return }
      const id = selected.id
      tasks = tasks.filter((t) => t.resume_id !== id)
      optimizationRecords = optimizationRecords.filter((r) => r.resume_id !== id)
      targetedRecords = targetedRecords.filter((r) => r.resume_id !== id)
      diagnosisRecords = diagnosisRecords.filter((r) => r.resume_id !== id)
      matchingRecords = matchingRecords.filter((r) => r.resume_id !== id)
      jobTargets = jobTargets.filter((t) => t.resume_id !== id)
      versions = versions.filter((v) => v.id !== id)
      const remaining = [...versions].sort((a, b) => b.updated_at.localeCompare(a.updated_at) || b.id - a.id)
      if (remaining[0]) remaining[0].is_selected = true
      res.end(JSON.stringify({ deleted: true, cancelled_running_tasks: 0 }))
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
      const task = { task_id: `task-${nextId++}`, status: 'created', input_snapshot: data, service: 'mock://model', config_revision: 1, task_type: 'entry_optimization', resume_id: data.resume_id ?? selectedVersion()?.id ?? null }
      tasks.push(task)
      res.end(JSON.stringify(task))
    } else if (path.match(/^\/api\/optimization-tasks\/[^/]+\/start$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      if (task) {
        task.status = 'succeeded'
        task.output = '优化后的文本'
        // 与真实后端一致：任务成功才落记录（工单 13——否则结果页删除旅程在 mock 下无数据可删）
        const snap = task.input_snapshot ?? {}
        optimizationRecords.unshift({
          id: `orec-${nextId++}`,
          task_id: taskId,
          type: task.task_type === 'full_resume_polish' ? 'full_resume_polish' : 'entry_optimization',
          title: task.task_type === 'full_resume_polish' ? '全文润色 · 全部模块' : '单条经历优化 · 工作经历 · 条目 1',
          created_at: new Date().toISOString(),
          raw_revision: snap.raw_revision ?? 1,
          structure_revision: snap.structure_revision ?? 1,
          scope: task.task_type === 'full_resume_polish' ? '当前结构化简历全文' : '工作经历 · 条目 1',
          resume_id: task.resume_id,
          input_snapshot: snap,
          output: task.output,
          config_revision: 1,
        })
      }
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
      const task = { task_id: `diag-${nextId++}`, status: 'created', input_snapshot: {}, service: 'mock://model', config_revision: 1, task_type: 'resume_diagnosis', resume_id: selectedVersion()?.id ?? null }
      tasks.push(task)
      res.end(JSON.stringify(task))
    } else if (path.match(/^\/api\/optimization-tasks\/[^/]+\/retry$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const previous = tasks.find((t) => t.task_id === taskId)
      retryFailedTask(res, previous, {
        notFoundDetail: '找不到可重试的优化任务。',
        notFailedDetail: '只有失败的优化任务可以重试。',
        noConfigDetail: '请先选择模型配置后再重试优化。',
        newTaskId: () => `task-${nextId++}`,
        inputSnapshot: previous?.input_snapshot,
        retriedFrom: taskId,
      })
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
      retryFailedTask(res, previous, {
        notFoundDetail: '找不到可重试的诊断任务。',
        notFailedDetail: '只有失败的诊断任务可以重试。',
        noConfigDetail: '请先选择模型配置后再重试诊断。',
        newTaskId: () => `diag-${nextId++}`,
        inputSnapshot: previous?.input_snapshot ?? {},
        retriedFrom: taskId,
      })
    } else if (path.match(/^\/api\/diagnosis-tasks\/[^/]+\/cancel$/) && method === 'POST') {
      res.end(JSON.stringify({ task_id: path.split('/')[3], status: 'cancelled' }))
    }
    // Matching tasks (V1 工单 08)
    else if (path === '/api/matching-preview' && method === 'POST') {
      const data = JSON.parse(body)
      const target = jobTargets.find((t) => t.id === data.job_target_id) ?? null
      res.end(JSON.stringify({
        input_snapshot: {
          scope: 'job_matching',
          sections: [],
          unrecognized_segments: [],
          allow_identity_info: Boolean(data.allow_identity_info),
          job_target: target ? { id: target.id, position_name: target.position_name, jd: target.jd, company: target.company } : null,
        },
        service: 'mock://model',
        config_id: data.config_id ?? 1,
        config_revision: 1,
        raw_revision: data.raw_revision ?? 1,
        structure_revision: data.structure_revision ?? 1,
        scope: 'job_matching',
      }))
    } else if (path === '/api/matching-tasks' && method === 'POST') {
      const data = JSON.parse(body)
      const target = jobTargets.find((t) => t.id === data.job_target_id) ?? null
      const task = {
        task_id: `match-${nextId++}`,
        status: 'created',
        input_snapshot: {
          scope: 'job_matching',
          sections: [],
          unrecognized_segments: [],
          allow_identity_info: Boolean(data.allow_identity_info),
          job_target: target ? { id: target.id, position_name: target.position_name, jd: target.jd, company: target.company } : null,
        },
        service: 'mock://model',
        config_revision: 1,
        task_type: 'job_matching',
        resume_id: data.resume_id ?? selectedVersion()?.id ?? null,
        job_target_id: data.job_target_id,
      }
      tasks.push(task)
      res.end(JSON.stringify(task))
    } else if (path.match(/^\/api\/matching-tasks\/[^/]+\/start$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      if (task) {
        task.status = 'succeeded'
        const target = task.input_snapshot?.job_target ?? { id: task.job_target_id, position_name: '示例岗位', jd: '', company: null }
        task.record = {
          id: `mrec-${nextId++}`,
          type: 'job_matching',
          resume_id: task.resume_id,
          job_target_id: task.job_target_id,
          raw_revision: 1,
          structure_revision: 1,
          input_snapshot: task.input_snapshot,
          target_snapshot: target,
          matching: {
            dimensions: [
              { key: 'keyword_match', name: '关键词匹配', score: 80, status: 'scored', basis: 'JD 关键词与简历用词对应', jd_evidence: ['任职要求关键词'], resume_evidence: ['工作经历 · 条目 1'] },
              { key: 'experience_match', name: '经历匹配', score: 70, status: 'scored', basis: '岗位职责与工作经历重合', jd_evidence: ['岗位职责'], resume_evidence: ['工作经历 · 条目 1'] },
              { key: 'skill_match', name: '技能匹配', score: 90, status: 'scored', basis: '技能要求与技能清单对应', jd_evidence: ['技能要求'], resume_evidence: ['技能清单'] },
            ],
            overall_score: 80,
            matched_keywords: [{ term: '服务开发', resume_evidence: '工作经历 · 条目 1' }],
            missing_keywords: ['页面开发'],
            matched_skills: [{ term: 'Python', resume_evidence: '技能清单' }],
            missing_skills: ['React'],
            missing_requirements: ['5 年以上经验'],
            disclaimer: '匹配分析是辅助判断，不预测招聘或录用结果。',
          },
          config_revision: 1,
        }
        matchingRecords.unshift({
          id: task.record.id,
          task_id: taskId,
          type: 'job_matching',
          created_at: new Date().toISOString(),
          resume_id: task.resume_id,
          resume_name: selectedVersion()?.name ?? null,
          job_target_id: task.job_target_id,
          raw_revision: 1,
          structure_revision: 1,
          config_revision: 1,
          input_snapshot: task.input_snapshot,
          target_snapshot: target,
          matching: task.record.matching,
          input_stale: false,
          target_stale: false,
        })
      }
      res.end(JSON.stringify({ task_id: taskId, status: 'running' }))
    } else if (path.match(/^\/api\/matching-tasks\/[^/]+\/events$/) && method === 'GET') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      res.setHeader('Content-Type', 'text/event-stream')
      res.end(`event: status\ndata: ${JSON.stringify({ task_id: taskId, status: task?.status ?? 'failed', record: task?.record ?? null, error_category: null })}\n\n`)
    } else if (path.match(/^\/api\/matching-tasks\/[^/]+\/retry$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const previous = tasks.find((t) => t.task_id === taskId)
      retryFailedTask(res, previous, {
        notFoundDetail: '找不到可重试的匹配任务。',
        notFailedDetail: '只有失败的匹配任务可以重试。',
        noConfigDetail: '请先选择模型配置后再重试匹配分析。',
        newTaskId: () => `match-${nextId++}`,
        inputSnapshot: previous?.input_snapshot ?? {},
        retriedFrom: taskId,
      })
    } else if (path.match(/^\/api\/matching-tasks\/[^/]+\/cancel$/) && method === 'POST') {
      res.end(JSON.stringify({ task_id: path.split('/')[3], status: 'cancelled' }))
    } else if (path === '/api/matching-records' && method === 'GET') {
      const url = new URL(req.url, 'http://localhost')
      const targetFilter = url.searchParams.get('job_target_id')
      const list = targetFilter ? matchingRecords.filter((r) => String(r.job_target_id) === targetFilter) : matchingRecords
      res.end(JSON.stringify({ records: list, resume_id: selectedVersion()?.id ?? null, resume_name: selectedVersion()?.name ?? null }))
    } else if (path.match(/^\/api\/matching-records\/[^/]+$/) && method === 'GET') {
      const id = path.split('/')[3]
      const record = matchingRecords.find((r) => r.id === id)
      if (!record) { res.statusCode = 404; res.end(JSON.stringify({ detail: '匹配记录不存在。' })) }
      else res.end(JSON.stringify({ record }))
    }
    // Targeted optimization tasks (V1 工单 10)
    else if (path === '/api/targeted-optimization-preview' && method === 'POST') {
      const data = JSON.parse(body)
      const target = jobTargets.find((t) => t.id === data.job_target_id) ?? null
      res.end(JSON.stringify({
        input_snapshot: {
          scope: 'targeted_optimization',
          sections: selectedVersion()?.content?.sections ?? [],
          unrecognized_segments: selectedVersion()?.content?.unrecognizedSegments ?? [],
          allow_identity_info: Boolean(data.allow_identity_info),
          job_target: target ? { id: target.id, position_name: target.position_name, jd: target.jd, company: target.company } : null,
        },
        service: 'mock://model',
        config_id: data.config_id ?? 1,
        config_revision: 1,
        raw_revision: data.raw_revision ?? 1,
        structure_revision: data.structure_revision ?? 1,
        scope: 'targeted_optimization',
      }))
    } else if (path === '/api/targeted-optimization-tasks' && method === 'POST') {
      const data = JSON.parse(body)
      const target = jobTargets.find((t) => t.id === data.job_target_id) ?? null
      const task = {
        task_id: `targeted-${nextId++}`,
        status: 'created',
        input_snapshot: {
          scope: 'targeted_optimization',
          sections: selectedVersion()?.content?.sections ?? [],
          unrecognized_segments: selectedVersion()?.content?.unrecognizedSegments ?? [],
          allow_identity_info: Boolean(data.allow_identity_info),
          job_target: target ? { id: target.id, position_name: target.position_name, jd: target.jd, company: target.company } : null,
        },
        service: 'mock://model',
        config_revision: 1,
        task_type: 'targeted_optimization',
        resume_id: data.resume_id ?? selectedVersion()?.id ?? null,
        job_target_id: data.job_target_id,
        job_category: data.job_category ?? null,
        strength: data.strength ?? null,
      }
      tasks.push(task)
      res.end(JSON.stringify(task))
    } else if (path.match(/^\/api\/targeted-optimization-tasks\/[^/]+\/start$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      if (task) {
        task.status = 'succeeded'
        const target = task.input_snapshot?.job_target ?? { id: task.job_target_id, position_name: '示例岗位', jd: '', company: null }
        const output = {
          resume_text: '## 工作经历\n\n星河科技｜工程师\n- 负责服务开发，覆盖团队核心页面方向\n',
          missing_keywords: ['页面开发'],
          missing_skills: ['React'],
        }
        task.record = {
          id: `tmrec-${nextId++}`,
          type: 'targeted_optimization',
          resume_id: task.resume_id,
          job_target_id: task.job_target_id,
          raw_revision: 1,
          structure_revision: 1,
          input_snapshot: task.input_snapshot,
          target_snapshot: target,
          output,
          config_revision: 1,
        }
        targetedRecords.unshift({
          id: task.record.id,
          task_id: taskId,
          type: 'targeted_optimization',
          created_at: new Date().toISOString(),
          resume_id: task.resume_id,
          resume_name: selectedVersion()?.name ?? null,
          job_target_id: task.job_target_id,
          raw_revision: 1,
          structure_revision: 1,
          config_revision: 1,
          input_snapshot: task.input_snapshot,
          target_snapshot: target,
          output,
          suggestion_states: {},
          suggestions: [],
          input_stale: false,
          target_stale: false,
        })
      }
      res.end(JSON.stringify({ task_id: taskId, status: 'running' }))
    } else if (path.match(/^\/api\/targeted-optimization-tasks\/[^/]+\/events$/) && method === 'GET') {
      const taskId = path.split('/')[3]
      const task = tasks.find((t) => t.task_id === taskId)
      res.setHeader('Content-Type', 'text/event-stream')
      res.end(`event: status\ndata: ${JSON.stringify({ task_id: taskId, status: task?.status ?? 'failed', record: task?.record ?? null, error_category: null })}\n\n`)
    } else if (path.match(/^\/api\/targeted-optimization-tasks\/[^/]+\/retry$/) && method === 'POST') {
      const taskId = path.split('/')[3]
      const previous = tasks.find((t) => t.task_id === taskId)
      retryFailedTask(res, previous, {
        notFoundDetail: '找不到可重试的定向优化任务。',
        notFailedDetail: '只有失败的定向优化任务可以重试。',
        noConfigDetail: '请先选择模型配置后再重试定向优化。',
        newTaskId: () => `targeted-${nextId++}`,
        inputSnapshot: previous?.input_snapshot ?? {},
        retriedFrom: taskId,
      })
    } else if (path.match(/^\/api\/targeted-optimization-tasks\/[^/]+\/cancel$/) && method === 'POST') {
      res.end(JSON.stringify({ task_id: path.split('/')[3], status: 'cancelled' }))
    } else if (path === '/api/targeted-optimization-records' && method === 'GET') {
      const url = new URL(req.url, 'http://localhost')
      const targetFilter = url.searchParams.get('job_target_id')
      const list = targetFilter ? targetedRecords.filter((r) => String(r.job_target_id) === targetFilter) : targetedRecords
      res.end(JSON.stringify({ records: list, resume_id: selectedVersion()?.id ?? null, resume_name: selectedVersion()?.name ?? null }))
    } else if (path.match(/^\/api\/targeted-optimization-records\/[^/]+$/) && method === 'GET') {
      const id = path.split('/')[3]
      const record = targetedRecords.find((r) => r.id === id)
      if (!record) { res.statusCode = 404; res.end(JSON.stringify({ detail: '岗位定向优化记录不存在。' })) }
      else res.end(JSON.stringify({ record }))
    }
    // 建议确认面（工单 04）：mock 提供空建议面，使确认对话框可打开；逐条写回旅程需要真实后端
    else if (path === '/api/suggestions/pending' && method === 'GET') {
      res.end(JSON.stringify({
        version: selectedVersion() ? { id: selectedVersion().id, name: selectedVersion().name } : null,
        suggestions: [],
        counts: { pending: 0, accepted: 0, rejected: 0, edited: 0 },
      }))
    }
    // Clear all
    else if (path === '/api/clear-all' && method === 'DELETE') {
      versions = []; configs = []; optimizationRecords = []; diagnosisRecords = []; matchingRecords = []; targetedRecords = []; tasks = []; jobTargets = []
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

server.keepAliveTimeout = 0
server.listen(18080, '127.0.0.1', () => {
  console.log('Mock API server running on http://127.0.0.1:18080')
})
