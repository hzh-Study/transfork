import js from '@eslint/js'
import tseslint from 'typescript-eslint'
import pluginVue from 'eslint-plugin-vue'
import vueParser from 'vue-eslint-parser'

export default tseslint.config(
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.vue'],
    languageOptions: {
      parser: vueParser,
      parserOptions: {
        parser: tseslint.parser,
        extraFileExtensions: ['.vue'],
      },
    },
  },
  ...pluginVue.configs['flat/recommended'],
  {
    files: ['**/*.{ts,vue}'],
    languageOptions: {
      globals: {
        EventSource: 'readonly',
        MessageEvent: 'readonly',
        fetch: 'readonly',
        document: 'readonly',
        window: 'readonly',
        navigator: 'readonly',
        URL: 'readonly',
        Blob: 'readonly',
        console: 'readonly',
        setTimeout: 'readonly',
        clearTimeout: 'readonly',
        setInterval: 'readonly',
        clearInterval: 'readonly',
        structuredClone: 'readonly',
        Intl: 'readonly',
        JSON: 'readonly',
        Promise: 'readonly',
        Date: 'readonly',
        Math: 'readonly',
        Number: 'readonly',
        String: 'readonly',
        Boolean: 'readonly',
        Array: 'readonly',
        Object: 'readonly',
        RegExp: 'readonly',
        Error: 'readonly',
        encodeURIComponent: 'readonly',
        decodeURIComponent: 'readonly',
        Buffer: 'readonly',
        process: 'readonly',
        globalThis: 'readonly',
      },
    },
    rules: {
      'vue/multi-word-component-names': 'off',
      'vue/max-attributes-per-line': 'off',
      'vue/singleline-html-element-content-newline': 'off',
      'vue/html-self-closing': 'off',
      'vue/html-closing-bracket-newline': 'off',
      'vue/attributes-order': 'off',
      'vue/no-v-html': 'off',
      'vue/require-default-prop': 'off',
      '@typescript-eslint/no-unused-vars': ['warn', { argsIgnorePattern: '^_' }],
      'no-undef': 'off',
    },
  },
  {
    // 断言预算字面量（CODING_STANDARDS 规则 6 的机械面）：timeout: 后只接受命名常量
    files: ['frontend/e2e/**/*.ts'],
    rules: {
      // Playwright 夹具签名 `async ({}, use)` 是框架惯用形（无依赖夹具），不算坏味道
      'no-empty-pattern': ['error', { allowObjectPatternsAsParameters: true }],
      'no-restricted-syntax': [
        'error',
        {
          selector: 'Property[key.name="timeout"] > Literal',
          message:
            '预算用 helpers 命名常量（NETWORK_ASSERT_TIMEOUT / FILE_WALL_TIMEOUT）或 spec 顶部具名常量；内联字面量违反 CODING_STANDARDS 规则 6。',
        },
      ],
    },
  },
  {
    ignores: ['node_modules/**', 'dist/**', 'test-results/**', '.scratch/**'],
  },
)
