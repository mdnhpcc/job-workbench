import { configDefaults, defineConfig } from 'vitest/config'
import base from './vite.config.mjs'

const clientRendererTests = [
  'src/components/collection/SearchForm.test.ts',
  'src/components/collection/AdvancedSettings.test.ts',
]

export default defineConfig({
  ...base,
  test: {
    projects: [
      {
        extends: true,
        test: {
          name: 'node',
          environment: configDefaults.environment,
          include: configDefaults.include,
          exclude: [...configDefaults.exclude, ...clientRendererTests],
        },
      },
      {
        extends: true,
        test: {
          name: 'client-renderer',
          include: clientRendererTests,
          exclude: configDefaults.exclude,
          environment: './test-support/vitest-client.environment.mjs',
        },
      },
    ],
  },
})
