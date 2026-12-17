import type { NodePerformanceData } from '../../stores/nodeRecommendation'
import { describe, expect, it } from 'vitest'
import {
  calculateLatencyScore,
  calculateNodeScore,
  calculateStabilityScore,
  calculateSuccessRateScore,
  findRecommendedNode,
  formatTimeSince,
  getScoreBgClass,
  getScoreColorClass,
  isAutoSwitchableGroupType,
  isBuiltInPolicy,
  isSwitchableRecommendation,
  SCORE_THRESHOLDS,
} from '../nodeScoring'

describe('nodeScoring', () => {
  describe('calculateLatencyScore', () => {
    it('returns 100 for latency <= 50ms', () => {
      expect(calculateLatencyScore([30])).toBe(100)
      expect(calculateLatencyScore([50])).toBe(100)
    })

    it('returns 0 for latency >= 5000ms', () => {
      expect(calculateLatencyScore([5000])).toBe(0)
      expect(calculateLatencyScore([10000])).toBe(0)
    })

    it('returns ~50 for latency around 500ms', () => {
      const score = calculateLatencyScore([500])
      expect(score).toBeGreaterThan(40)
      expect(score).toBeLessThan(60)
    })

    it('returns 0 for empty array', () => {
      expect(calculateLatencyScore([])).toBe(0)
    })

    it('filters out null values', () => {
      expect(calculateLatencyScore([null, 50, null])).toBe(100)
    })

    it('calculates average for multiple values', () => {
      const score = calculateLatencyScore([50, 50, 50])
      expect(score).toBe(100)
    })
  })

  describe('calculateStabilityScore', () => {
    it('returns 50 for a single data point (neutral, no variance yet)', () => {
      expect(calculateStabilityScore([100])).toBe(50)
    })

    it('returns 0 when there are no successful measurements', () => {
      expect(calculateStabilityScore([])).toBe(0)
      expect(calculateStabilityScore([null, null])).toBe(0)
    })

    it('returns 100 for very stable latencies (low CV)', () => {
      // All same values = CV of 0
      expect(calculateStabilityScore([100, 100, 100, 100])).toBe(100)
    })

    it('returns 0 for highly variable latencies (high CV)', () => {
      // Very high variation
      expect(calculateStabilityScore([100, 1000, 50, 2000])).toBe(0)
    })

    it('filters out null values', () => {
      expect(calculateStabilityScore([null, 100, 100, null])).toBe(100)
    })
  })

  describe('calculateSuccessRateScore', () => {
    it('returns 0 for empty history', () => {
      expect(calculateSuccessRateScore([])).toBe(0)
    })

    it('returns 100 for all successful', () => {
      expect(
        calculateSuccessRateScore([
          { success: true },
          { success: true },
          { success: true },
        ]),
      ).toBe(100)
    })

    it('returns 0 for all failed', () => {
      expect(
        calculateSuccessRateScore([{ success: false }, { success: false }]),
      ).toBe(0)
    })

    it('returns correct percentage', () => {
      expect(
        calculateSuccessRateScore([{ success: true }, { success: false }]),
      ).toBe(50)
    })
  })

  describe('calculateNodeScore', () => {
    it('returns 0 for empty history', () => {
      const data = {
        nodeName: 'test',
        history: [],
        lastTestTime: Date.now(),
        score: null,
      }
      expect(calculateNodeScore(data)).toBe(0)
    })

    it('calculates weighted score correctly', () => {
      const data = {
        nodeName: 'test',
        history: [
          { timestamp: Date.now(), latency: 50, success: true },
          { timestamp: Date.now(), latency: 50, success: true },
        ],
        lastTestTime: Date.now(),
        score: null,
      }
      // With low latency, stable, 100% success, should be high score
      const score = calculateNodeScore(data)
      expect(score).toBeGreaterThan(80)
    })

    it('respects custom weights', () => {
      const data = {
        nodeName: 'test',
        history: [
          { timestamp: Date.now(), latency: 50, success: true },
          { timestamp: Date.now(), latency: 50, success: true },
        ],
        lastTestTime: Date.now(),
        score: null,
      }
      const weights = { latency: 100, stability: 0, successRate: 0 }
      const score = calculateNodeScore(data, weights)
      expect(score).toBe(100) // Only latency matters, and it's perfect
    })

    it('scores an all-failed node at 0 (never recommend a dead node)', () => {
      const data = {
        nodeName: 'dead',
        history: [
          { timestamp: Date.now(), latency: null, success: false },
          { timestamp: Date.now(), latency: null, success: false },
          { timestamp: Date.now(), latency: null, success: false },
        ],
        lastTestTime: Date.now(),
        score: null,
      }
      // Previously this returned 15 (neutral stability score leaking through),
      // which let a 100%-failing node outrank never-tested nodes.
      expect(calculateNodeScore(data)).toBe(0)
    })
  })

  describe('getScoreColorClass', () => {
    it('returns text-success for score >= 80', () => {
      expect(getScoreColorClass(80)).toBe('text-success')
      expect(getScoreColorClass(100)).toBe('text-success')
    })

    it('returns text-warning for score >= 50 and < 80', () => {
      expect(getScoreColorClass(50)).toBe('text-warning')
      expect(getScoreColorClass(79)).toBe('text-warning')
    })

    it('returns text-error for score < 50', () => {
      expect(getScoreColorClass(49)).toBe('text-error')
      expect(getScoreColorClass(0)).toBe('text-error')
    })
  })

  describe('getScoreBgClass', () => {
    it('returns bg-success/20 for score >= 80', () => {
      expect(getScoreBgClass(80)).toBe('bg-success/20')
    })

    it('returns bg-warning/20 for score >= 50 and < 80', () => {
      expect(getScoreBgClass(50)).toBe('bg-warning/20')
    })

    it('returns bg-error/20 for score < 50', () => {
      expect(getScoreBgClass(49)).toBe('bg-error/20')
    })
  })

  describe('formatTimeSince', () => {
    it('formats seconds correctly', () => {
      const now = Date.now()
      expect(formatTimeSince(now - 30000)).toBe('30s ago')
    })

    it('formats minutes correctly', () => {
      const now = Date.now()
      expect(formatTimeSince(now - 120000)).toBe('2m ago')
    })

    it('formats hours correctly', () => {
      const now = Date.now()
      expect(formatTimeSince(now - 7200000)).toBe('2h ago')
    })

    it('formats days correctly', () => {
      const now = Date.now()
      expect(formatTimeSince(now - 172800000)).toBe('2d ago')
    })

    it('clamps future timestamps to 0s instead of showing negatives', () => {
      const now = Date.now()
      expect(formatTimeSince(now + 120000)).toBe('0s ago')
    })
  })

  describe('sCORE_THRESHOLDS', () => {
    it('has correct threshold values', () => {
      expect(SCORE_THRESHOLDS.good).toBe(80)
      expect(SCORE_THRESHOLDS.medium).toBe(50)
    })
  })

  describe('recommendation safeguards', () => {
    const now = Date.now()
    const perf = (nodeName: string, latency: number): NodePerformanceData => ({
      nodeName,
      history: [
        { timestamp: now, latency, success: true },
        { timestamp: now, latency, success: true },
      ],
      lastTestTime: now,
      score: null,
    })

    it('recognises kernel built-in policies', () => {
      for (const name of [
        'DIRECT',
        'REJECT',
        'REJECT-DROP',
        'PASS',
        'COMPATIBLE',
      ]) {
        expect(isBuiltInPolicy(name)).toBe(true)
      }
      expect(isBuiltInPolicy('direct')).toBe(true)
      expect(isBuiltInPolicy('HK-01')).toBe(false)
    })

    it('only auto-switches selector groups', () => {
      expect(isAutoSwitchableGroupType('Selector')).toBe(true)
      expect(isAutoSwitchableGroupType('URLTest')).toBe(false)
      expect(isAutoSwitchableGroupType('Fallback')).toBe(false)
      expect(isAutoSwitchableGroupType('LoadBalance')).toBe(false)
    })

    it('rejects built-in, nested-group and unchanged targets', () => {
      const groups = new Set(['🚀 节点选择'])
      expect(isSwitchableRecommendation(null, 'HK-01', groups)).toBe(false)
      expect(isSwitchableRecommendation('HK-01', 'HK-01', groups)).toBe(false)
      expect(isSwitchableRecommendation('DIRECT', 'HK-01', groups)).toBe(false)
      expect(isSwitchableRecommendation('🚀 节点选择', 'HK-01', groups)).toBe(
        false,
      )
      expect(isSwitchableRecommendation('HK-02', 'HK-01', groups)).toBe(true)
    })

    it('never recommends DIRECT even when it scores highest', () => {
      const data = new Map<string, NodePerformanceData>([
        ['DIRECT', perf('DIRECT', 1)],
        ['HK-01', perf('HK-01', 100)],
      ])
      expect(findRecommendedNode(['DIRECT', 'HK-01'], data, [])).toBe('HK-01')
    })

    it('returns null when only built-in policies have data', () => {
      const data = new Map<string, NodePerformanceData>([
        ['DIRECT', perf('DIRECT', 1)],
        ['REJECT', perf('REJECT', 1)],
      ])
      expect(findRecommendedNode(['DIRECT', 'REJECT'], data, [])).toBeNull()
    })
  })
})
