# 业务不变量（biz）

> 规范性来源标注于每条。当前行为描述见 `docs/knowledge/domain-model.md` §8（BR-01～BR-18），
> 不得把未确认的现状单独升级为硬规则。

## 已确认硬约束

### INV-BIZ-01 单可信使用者实例，无角色体系
- **规则**：产品不提供注册/登录/JWT/RBAC；同一实例内可信使用者共享全部数据，无实例内权限分级。
- **来源**：`docs/adr/0001-single-trusted-user-instance.md`；`CODING_STANDARDS.md` 导航指针（违反 ADR 直接打回）。
- **评审影响**：不得为「多用户」需求直接加账号体系；范围外功能先开票并改 ADR/产品边界。

### INV-BIZ-02 业务正文信封加密与实例密码派生
- **规则**：实例密码派生 KEK，DEK 由 KEK 封装存 `instance_lock.data_key_wrapped`；业务正文列以 DEK 做 Fernet 字段加密（前缀 `ENC1$`）；API Key 由部署密钥 `OFFRESUME_ENCRYPTION_KEY` 单独封装，与字段密文分层。锁定/销毁/重启清空进程内 DEK。
- **来源**：`docs/adr/0003-envelope-data-encryption.md`。
- **评审影响**：新正文列须走既有加密类型；不得把 API Key 与业务 DEK 混为一层；日志禁止输出密钥/密文形态。

### INV-BIZ-03 简历版本化解析状态与过期结构
- **规则**：每份简历版本独立拥有原始简历文本、结构化简历与解析状态；原文变更后结构化内容过期，过期内容只读，不得用于编辑/AI/提取/检测/导出，须重新解析。
- **来源**：`docs/adr/0002-versioned-resume-parse-state.md`；`GLOSSARY.md`「过期结构化内容」。
- **评审影响**：相关接口在过期时应统一拒绝（现状为 409，见 knowledge）；不得绕过版本号比对直接写过期结构。

### INV-BIZ-04 术语与 Avoid 词条
- **规则**：命名与用户可见文案使用 `GLOSSARY.md` 表内术语；Avoid 词条（如指代当前简历内容时的「原文」）为评审打回项；无条件 Avoid 由 `scripts/check-glossary-avoid.py` 在 pre-push/CI 强制。
- **来源**：`GLOSSARY.md`；`CODING_STANDARDS.md` 导航指针。
- **评审影响**：新增文案/标识符先查 Avoid；改术语先改 GLOSSARY 再改代码。

### INV-BIZ-05 隐私外发门禁（产品已确认边界）
- **规则**：除用户对当前模型地址显式确认后的 AI 请求外，不向外部发送简历内容；直接身份信息默认从模型请求剔除，须按单次请求放行；检测/解析/档案提取本地完成。
- **来源**：`service-boundary.md` 显性边界；`docs/product/requirements.md` 产品边界；与 ADR-0001/0003 一致的隐私承诺。
- **评审影响**：任何新增外发路径必须走确认与身份过滤；不得把「本地能力」改成默认上云。

## 待确认（不得当作已确认硬规则）

- 任务状态机精确转移条件、保留期天数、超时秒数等数值：当前行为见 `domain-model.md` §7/§8，**未**单独取得跨需求不变量确认；Spec 若需冻结数值须显式确认。
- 优化强度档位、ATS/风险规则条数等产品细节：以 `GLOSSARY.md` 与后续 Spec 为准，实现漂移时以已确认 Spec 修正而非「保持现状」。

## 无确认时的写法

若后续发现某规则仅有扫描/现状证据、无 ADR/GLOSSARY/用户确认来源，移入本节「待确认」，并在 knowledge 标注出处；禁止写成「必须保持现有实现」。
