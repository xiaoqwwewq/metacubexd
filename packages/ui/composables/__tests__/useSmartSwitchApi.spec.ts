import { describe, expect, it } from 'vitest'
import { resolveSmartSwitchBase } from '../useSmartSwitchApi'

describe('resolveSmartSwitchBase', () => {
  const at9090 = { protocol: 'http:', hostname: '10.10.10.1', port: '9090' }
  const at9095 = { protocol: 'http:', hostname: '10.10.10.1', port: '9095' }

  it('lets an explicit setting win and strips trailing slashes', () => {
    expect(resolveSmartSwitchBase('http://10.10.10.1:9095/', at9090)).toBe(
      'http://10.10.10.1:9095',
    )
  })

  it('defaults to the engine port on the current host', () => {
    expect(resolveSmartSwitchBase('', at9090)).toBe('http://10.10.10.1:9095')
  })

  it('keeps requests same-origin when the panel is served by the engine', () => {
    expect(resolveSmartSwitchBase('', at9095)).toBe('')
  })

  it('treats whitespace as unset', () => {
    expect(resolveSmartSwitchBase('   ', at9090)).toBe('http://10.10.10.1:9095')
  })
})
