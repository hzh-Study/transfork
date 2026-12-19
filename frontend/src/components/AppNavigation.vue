<template>
  <nav aria-label="主要导航" class="border-b border-slate-200 bg-white">
    <div class="mx-auto flex max-w-6xl gap-2 px-5 py-3 sm:px-8">
      <RouterLink to="/" class="rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-100">简历</RouterLink>
      <RouterLink to="/diagnosis" class="rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-100">全文诊断</RouterLink>
      <RouterLink to="/results" class="rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-100">结果记录</RouterLink>
      <RouterLink to="/settings/models" class="rounded-lg px-3 py-2 text-sm text-slate-700 hover:bg-slate-100">模型配置</RouterLink>
    </div>
  </nav>
</template>
