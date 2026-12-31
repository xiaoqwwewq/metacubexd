import type { ProviderInfo } from './types'

// Defaults / migrations applied to a settings object before the forms render.
export function ensureSettingsForms(
  settings: any,
  targetGroupNames: string[],
  providers: ProviderInfo[],
) {
  if (!settings) return
  if (!settings.sampling) settings.sampling = {}
  if (!settings.sampling.active) {
    settings.sampling.active = {
      enabled: false,
      stale_minutes: 10,
      max_nodes: 20,
      concurrency: 4,
      idle_window: '02:00-06:00',
      idle_max_nodes: 40,
      idle_concurrency: 6,
      timeout_ms: 5000,
      min_interval_sec: 60,
      test_url: '',
    }
  }
  if (!settings.sampling.hot_probe) {
    settings.sampling.hot_probe = {
      enabled: true,
      interval_sec: 60,
      timeout_ms: 3000,
      concurrency: 2,
      candidate_count: 3,
    }
  }
  if (settings.sampling.provider_sync_interval_sec === undefined) {
    settings.sampling.provider_sync_interval_sec = 1800
  }
  if (!settings.egress) {
    settings.egress = {
      enabled: true,
      groups: {},
      rep_probe_interval_sec: 420,
      current_ip_sibling_probe: true,
      rep_timeout_ms: 3000,
      same_ip_min_score: 60,
      same_ip_timeout_ms: 2000,
      other_ip_candidates: 3,
      cf_pause_pct: 80,
      same_ip_recent_sec: 900,
      large_group_threshold: 150,
      rep_topk_enabled: true,
      rep_topk_count: 5,
      rep_topk_candidate_min_score: 60,
      rep_topk_candidate_max_age_sec: 840,
      rep_topk_full_interval_sec: 21600,
      rep_topk_full_cooldown_sec: 300,
      rep_topk_full_max_per_hour: 6,
    }
  }
  const egr = settings.egress
  if (egr.rep_topk_enabled === undefined) egr.rep_topk_enabled = true
  if (egr.rep_topk_count === undefined) egr.rep_topk_count = 5
  if (egr.rep_topk_candidate_min_score === undefined)
    egr.rep_topk_candidate_min_score = 60
  if (egr.rep_topk_candidate_max_age_sec === undefined)
    egr.rep_topk_candidate_max_age_sec = 840
  if (egr.rep_topk_full_interval_sec === undefined)
    egr.rep_topk_full_interval_sec = 21600
  if (egr.rep_topk_full_cooldown_sec === undefined)
    egr.rep_topk_full_cooldown_sec = 300
  if (egr.rep_topk_full_max_per_hour === undefined)
    egr.rep_topk_full_max_per_hour = 6
  if (egr.rep_topk_fill_site_ok === undefined) egr.rep_topk_fill_site_ok = true
  if (egr.site_check_enabled === undefined) egr.site_check_enabled = true
  if (!Array.isArray(egr.site_check_sites)) {
    egr.site_check_sites = [
      'https://locmod.com/',
      'https://www.xgdn.com/148.html',
      'https://www.cloudflare.com/',
    ]
  }
  if (egr.site_check_rounds === undefined) egr.site_check_rounds = 3
  if (egr.site_check_pass_ratio === undefined) egr.site_check_pass_ratio = 0.5
  if (egr.site_check_min_pass === undefined) egr.site_check_min_pass = 0
  if (egr.site_check_interval_sec === undefined)
    egr.site_check_interval_sec = 14400
  if (egr.site_check_timeout_ms === undefined) egr.site_check_timeout_ms = 8000
  if (egr.site_check_max_age_sec === undefined)
    egr.site_check_max_age_sec = 43200
  if (egr.site_gate_enabled === undefined) egr.site_gate_enabled = true
  if (!settings.groups) settings.groups = {}
  for (const name of targetGroupNames) {
    if (!settings.groups[name]) settings.groups[name] = {}
    if (settings.groups[name].freeze_enabled === undefined) {
      settings.groups[name].freeze_enabled = true
    }
    if (!Array.isArray(settings.groups[name].candidates)) {
      settings.groups[name].candidates = []
    }
    if (settings.groups[name].fallback_group === undefined) {
      settings.groups[name].fallback_group = ''
    }
    if (settings.groups[name].rule_only === undefined) {
      settings.groups[name].rule_only = false
    }
    if (!settings.groups[name].color_thresholds) {
      settings.groups[name].color_thresholds = {
        green_max_ms: null,
        yellow_max_ms: null,
      }
    }
  }
  if (!settings.database) {
    settings.database = {
      path: '',
      max_mb: 100,
      samples_days: 7,
      decisions_days: 30,
      snapshots_days: 3,
      cf_days: 30,
      connection_days: 3,
      passive_days: 14,
    }
  }
  if (!settings.node_stats) {
    settings.node_stats = {
      enabled: true,
      path: '',
      max_mb: 200,
      raw_days: 7,
      snapshot_days: 30,
      hourly_days: 365,
    }
  }
  if (settings.database.cf_days === undefined) {
    settings.database.cf_days = 30
  }
  if (settings.database.connection_days === undefined) {
    settings.database.connection_days = 3
  }
  if (settings.database.passive_days === undefined) {
    settings.database.passive_days = 14
  }
  if (settings.database.roll_enabled === undefined) {
    settings.database.roll_enabled = true
  }
  if (settings.database.roll_start_pct === undefined) {
    settings.database.roll_start_pct = 60
  }
  if (settings.database.roll_switch_pct === undefined) {
    settings.database.roll_switch_pct = 88
  }
  if (settings.database.roll_warm_hours === undefined) {
    settings.database.roll_warm_hours = 2
  }
  if (settings.database.roll_cleanup_sec === undefined) {
    settings.database.roll_cleanup_sec = 600
  }
  if (!settings.router) settings.router = {}
  if (!settings.router.access) {
    settings.router.access = {
      enabled: true,
      allow_loopback: true,
      allow_private: true,
      allow_local_subnets: true,
      allow_networks: [],
      deny_networks: [],
      allow_public: false,
      host_check: true,
      allowed_hosts: [],
      cors_any_origin: false,
      secret_export_local_only: true,
      allow_secret_export_private: false,
    }
  }
  const acc = settings.router.access
  if (!Array.isArray(acc.allow_networks)) acc.allow_networks = []
  if (!Array.isArray(acc.deny_networks)) acc.deny_networks = []
  if (!Array.isArray(acc.allowed_hosts)) acc.allowed_hosts = []
  if (!settings.ui) {
    settings.ui = { rule_preview_refresh_sec: 15 }
  }
  if (!settings.ui_prefs) {
    settings.ui_prefs = {
      active_tab: 'status',
      recommend: { only_enabled: false, only_selector: false },
      logs: { scope: 'all', mode: 'all', search: '', groups: [] },
    }
  }
  if (settings.ui.log_dedupe_minutes === undefined) {
    settings.ui.log_dedupe_minutes = 5
  }
  if (!settings.scoring) settings.scoring = {}
  if (!settings.scoring.health_gate) {
    settings.scoring.health_gate = {
      enabled: true,
      last_n: 4,
      max_fail: 0,
      min_success_pct: 100,
      min_latency_score: 0,
      min_stability_score: 0,
    }
  }
  if (!settings.scoring.score_mode) {
    settings.scoring.score_mode = 'window'
  }
  if (!settings.scoring.recent_n) {
    settings.scoring.recent_n = 4
  }
  if (!settings.rule_priority_mode) {
    settings.rule_priority_mode = 'per_target'
  }
  if (settings.max_targets_per_round === undefined) {
    settings.max_targets_per_round = 2
  }
  if (!settings.scoring.score_plan) {
    settings.scoring.score_plan = 'overlay'
  }
  const colorDefaults: Record<string, any> = {
    green_max_ms: 350,
    yellow_max_ms: 600,
    window_minutes: 30,
    observe_n: 6,
    green_reward: 1.5,
    green_reward_cap: 6,
    green_reward_max_streak: 4,
    latest_yellow_penalty: 8,
    latest_red_penalty: 16,
    other_yellow_penalty: 2,
    other_red_penalty: 4,
    penalty_cap: 24,
    gap_minutes: 15,
    gap_adaptive: true,
    gap_penalty: 5,
    gap_penalty_cap: 10,
    red_streak_penalty: 8,
    fallback_red_streak: 3,
    red_debounce: true,
    intensity: 1,
    recency_decay: true,
    recency_decay_floor: 0.5,
    green_recovery_delay: 1,
  }
  if (!settings.scoring.color) {
    settings.scoring.color = { ...colorDefaults }
  } else {
    for (const [key, value] of Object.entries(colorDefaults)) {
      if (settings.scoring.color[key] === undefined) {
        settings.scoring.color[key] = value
      }
    }
  }
  for (const provider of providers) {
    if (!settings.providers_manual[provider.name]) {
      settings.providers_manual[provider.name] = {
        total_gb: 0,
        used_gb: 0,
        expire_at: '',
      }
    }
  }
}

// Body of POST /api/settings: keeps the exact shape the page used to send.
export function buildSettingsPayload(s: any): Record<string, any> {
  return {
    manage_all_groups: !!s.manage_all_groups,
    rule_priority_mode: s.rule_priority_mode || 'per_target',
    max_targets_per_round: Number(s.max_targets_per_round ?? 2),
    scoring: {
      weights: {
        latency: Number(s.scoring.weights.latency),
        stability: Number(s.scoring.weights.stability),
        successRate: Number(s.scoring.weights.successRate),
      },
      qualified_score: Number(s.scoring.qualified_score),
      min_samples: Number(s.scoring.min_samples),
      window_minutes: Number(s.scoring.window_minutes),
      score_mode: s.scoring.score_mode || 'window',
      recent_n: Number(s.scoring.recent_n ?? 4),
      score_plan: s.scoring.score_plan || 'overlay',
      color: {
        green_max_ms: Number(s.scoring.color.green_max_ms),
        yellow_max_ms: Number(s.scoring.color.yellow_max_ms),
        window_minutes: Number(s.scoring.color.window_minutes),
        observe_n: Number(s.scoring.color.observe_n),
        green_reward: Number(s.scoring.color.green_reward),
        green_reward_cap: Number(s.scoring.color.green_reward_cap),
        green_reward_max_streak: Number(
          s.scoring.color.green_reward_max_streak,
        ),
        latest_yellow_penalty: Number(s.scoring.color.latest_yellow_penalty),
        latest_red_penalty: Number(s.scoring.color.latest_red_penalty),
        other_yellow_penalty: Number(s.scoring.color.other_yellow_penalty),
        other_red_penalty: Number(s.scoring.color.other_red_penalty),
        penalty_cap: Number(s.scoring.color.penalty_cap),
        gap_minutes: Number(s.scoring.color.gap_minutes),
        gap_adaptive: !!s.scoring.color.gap_adaptive,
        gap_penalty: Number(s.scoring.color.gap_penalty),
        gap_penalty_cap: Number(s.scoring.color.gap_penalty_cap),
        red_streak_penalty: Number(s.scoring.color.red_streak_penalty),
        fallback_red_streak: Number(s.scoring.color.fallback_red_streak),
        red_debounce: !!s.scoring.color.red_debounce,
        intensity: Number(s.scoring.color.intensity),
        recency_decay: !!s.scoring.color.recency_decay,
        recency_decay_floor: Number(s.scoring.color.recency_decay_floor),
        green_recovery_delay: Number(s.scoring.color.green_recovery_delay),
      },
      health_gate: {
        enabled: !!s.scoring.health_gate?.enabled,
        last_n: Number(s.scoring.health_gate?.last_n ?? 4),
        max_fail: Number(s.scoring.health_gate?.max_fail ?? 0),
        min_success_pct: Number(s.scoring.health_gate?.min_success_pct ?? 100),
        min_latency_score: Number(
          s.scoring.health_gate?.min_latency_score ?? 0,
        ),
        min_stability_score: Number(
          s.scoring.health_gate?.min_stability_score ?? 0,
        ),
      },
    },
    sampling: {
      min_test_interval_sec: Number(s.sampling.min_test_interval_sec),
      poll_seconds: Number(s.sampling.poll_seconds),
      stale_minutes: Number(s.sampling.stale_minutes),
      active: {
        enabled: !!s.sampling.active?.enabled,
        stale_minutes: Number(s.sampling.active?.stale_minutes ?? 10),
        max_nodes: Number(s.sampling.active?.max_nodes ?? 20),
        concurrency: Number(s.sampling.active?.concurrency ?? 4),
        idle_window: s.sampling.active?.idle_window || '02:00-06:00',
        idle_max_nodes: Number(s.sampling.active?.idle_max_nodes ?? 40),
        idle_concurrency: Number(s.sampling.active?.idle_concurrency ?? 6),
        timeout_ms: Number(s.sampling.active?.timeout_ms ?? 5000),
        min_interval_sec: Number(s.sampling.active?.min_interval_sec ?? 60),
        test_url: s.sampling.active?.test_url || '',
      },
      hot_probe: {
        enabled: s.sampling.hot_probe?.enabled !== false,
        interval_sec: Number(s.sampling.hot_probe?.interval_sec ?? 60),
        timeout_ms: Number(s.sampling.hot_probe?.timeout_ms ?? 3000),
        concurrency: Number(s.sampling.hot_probe?.concurrency ?? 2),
        candidate_count: Number(s.sampling.hot_probe?.candidate_count ?? 3),
      },
      provider_sync_interval_sec: Number(
        s.sampling.provider_sync_interval_sec ?? 1800,
      ),
    },
    egress: {
      enabled: s.egress?.enabled !== false,
      groups: s.egress?.groups || {},
      rep_probe_interval_sec: Number(s.egress?.rep_probe_interval_sec ?? 420),
      current_ip_sibling_probe: s.egress?.current_ip_sibling_probe !== false,
      rep_timeout_ms: Number(s.egress?.rep_timeout_ms ?? 3000),
      same_ip_min_score: Number(s.egress?.same_ip_min_score ?? 60),
      same_ip_timeout_ms: Number(s.egress?.same_ip_timeout_ms ?? 2000),
      other_ip_candidates: Number(s.egress?.other_ip_candidates ?? 3),
      cf_pause_pct: Number(s.egress?.cf_pause_pct ?? 80),
      same_ip_recent_sec: Number(s.egress?.same_ip_recent_sec ?? 900),
      large_group_threshold: Number(s.egress?.large_group_threshold ?? 150),
      rep_topk_enabled: s.egress?.rep_topk_enabled !== false,
      rep_topk_count: Number(s.egress?.rep_topk_count ?? 5),
      rep_topk_candidate_min_score: Number(
        s.egress?.rep_topk_candidate_min_score ?? 60,
      ),
      rep_topk_candidate_max_age_sec: Number(
        s.egress?.rep_topk_candidate_max_age_sec ?? 840,
      ),
      rep_topk_full_interval_sec: Number(
        s.egress?.rep_topk_full_interval_sec ?? 21600,
      ),
      rep_topk_full_cooldown_sec: Number(
        s.egress?.rep_topk_full_cooldown_sec ?? 300,
      ),
      rep_topk_full_max_per_hour: Number(
        s.egress?.rep_topk_full_max_per_hour ?? 6,
      ),
      rep_topk_fill_site_ok: s.egress?.rep_topk_fill_site_ok !== false,
      site_check_enabled: s.egress?.site_check_enabled !== false,
      site_check_sites: Array.isArray(s.egress?.site_check_sites)
        ? s.egress.site_check_sites
        : [],
      site_check_rounds: Number(s.egress?.site_check_rounds ?? 3),
      site_check_pass_ratio: Number(s.egress?.site_check_pass_ratio ?? 0.5),
      site_check_min_pass: Number(s.egress?.site_check_min_pass ?? 0),
      site_check_interval_sec: Number(
        s.egress?.site_check_interval_sec ?? 14400,
      ),
      site_check_timeout_ms: Number(s.egress?.site_check_timeout_ms ?? 8000),
      site_check_max_age_sec: Number(s.egress?.site_check_max_age_sec ?? 43200),
      site_gate_enabled: s.egress?.site_gate_enabled !== false,
    },
    freeze: {
      enabled: !!s.freeze.enabled,
      hours: Number(s.freeze.hours),
    },
    dry_run: { hours: Number(s.dry_run.hours) },
    anti_flap: {
      cooldown_sec: Number(s.anti_flap.cooldown_sec),
      max_switches_per_hour: Number(s.anti_flap.max_switches_per_hour),
      margin: Number(s.anti_flap.margin),
      confirm_rounds: Number(s.anti_flap.confirm_rounds),
      rule_margin: Number(s.anti_flap.rule_margin ?? 3),
      emergency_enabled: s.anti_flap.emergency_enabled !== false,
      emergency_cooldown_sec: Number(s.anti_flap.emergency_cooldown_sec ?? 60),
      emergency_max_switches_per_hour: Number(
        s.anti_flap.emergency_max_switches_per_hour ?? 15,
      ),
    },
    groups: s.groups || {},
    database: {
      path: s.database?.path || '',
      max_mb: Number(s.database?.max_mb ?? 100),
      samples_days: Number(s.database?.samples_days ?? 7),
      decisions_days: Number(s.database?.decisions_days ?? 30),
      snapshots_days: Number(s.database?.snapshots_days ?? 3),
      cf_days: Number(s.database?.cf_days ?? 30),
      connection_days: Number(s.database?.connection_days ?? 3),
      passive_days: Number(s.database?.passive_days ?? 14),
      roll_enabled: s.database?.roll_enabled !== false,
      roll_start_pct: Number(s.database?.roll_start_pct ?? 60),
      roll_switch_pct: Number(s.database?.roll_switch_pct ?? 88),
      roll_warm_hours: Number(s.database?.roll_warm_hours ?? 2),
      roll_cleanup_sec: Number(s.database?.roll_cleanup_sec ?? 600),
    },
    node_stats: {
      enabled: !!s.node_stats?.enabled,
      path: s.node_stats?.path || '',
      max_mb: Number(s.node_stats?.max_mb ?? 200),
      raw_days: Number(s.node_stats?.raw_days ?? 7),
      snapshot_days: Number(s.node_stats?.snapshot_days ?? 30),
      hourly_days: Number(s.node_stats?.hourly_days ?? 365),
    },
    router: {
      access: {
        enabled: s.router?.access?.enabled !== false,
        allow_loopback: s.router?.access?.allow_loopback !== false,
        allow_private: s.router?.access?.allow_private !== false,
        allow_local_subnets: s.router?.access?.allow_local_subnets !== false,
        allow_public: false,
        host_check: s.router?.access?.host_check !== false,
        cors_any_origin: !!s.router?.access?.cors_any_origin,
        secret_export_local_only:
          s.router?.access?.secret_export_local_only !== false,
        allow_secret_export_private:
          !!s.router?.access?.allow_secret_export_private,
        allow_networks: (s.router?.access?.allow_networks || [])
          .map((x: string) => String(x).trim())
          .filter(Boolean),
        deny_networks: (s.router?.access?.deny_networks || [])
          .map((x: string) => String(x).trim())
          .filter(Boolean),
        allowed_hosts: (s.router?.access?.allowed_hosts || [])
          .map((x: string) => String(x).trim())
          .filter(Boolean),
      },
    },
    ui: {
      rule_preview_refresh_sec: Number(s.ui?.rule_preview_refresh_sec ?? 15),
      log_dedupe_minutes: Number(s.ui?.log_dedupe_minutes ?? 5),
    },
  }
}
