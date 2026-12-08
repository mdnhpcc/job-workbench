import { builtinEnvironments } from 'vitest/environments'

// Vue's custom renderer needs client-compiled SFCs while retaining Node setup.
export default {
  ...builtinEnvironments.node,
  name: 'node-client-renderer',
  viteEnvironment: 'client',
}
