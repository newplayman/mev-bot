use crate::{AtsError, Result, config::Quota, request::Anchor};
use serde_json::{Value, json};
use sqlx::{
    Row, SqlitePool,
    sqlite::{SqliteConnectOptions, SqliteJournalMode, SqlitePoolOptions, SqliteSynchronous},
};
use std::{path::Path, time::Duration};

#[derive(Clone)]
pub struct Store {
    pub(crate) pool: SqlitePool,
    pub(crate) bound_mode: Option<String>,
}

#[derive(Debug, Clone)]
pub struct OpportunityObservationEvidence<'a> {
    pub net_profit_raw: Option<&'a str>,
    pub cost_complete: bool,
    pub state_complete: bool,
    pub anchor_id: Option<&'a str>,
    pub anchor_hash: Option<&'a str>,
}

impl<'a> OpportunityObservationEvidence<'a> {
    pub fn new(
        net_profit_raw: Option<&'a str>,
        cost_complete: bool,
        state_complete: bool,
        anchor_id: Option<&'a str>,
        anchor_hash: Option<&'a str>,
    ) -> Self {
        Self {
            net_profit_raw,
            cost_complete,
            state_complete,
            anchor_id,
            anchor_hash,
        }
    }

    pub fn is_complete(&self) -> bool {
        self.cost_complete
            && self.state_complete
            && self
                .anchor_id
                .map(|s| !s.trim().is_empty())
                .unwrap_or(false)
            && self
                .anchor_hash
                .map(|s| !s.trim().is_empty())
                .unwrap_or(false)
            && self.net_profit_raw.is_some()
    }

    pub fn parsed_profit(&self) -> Option<i128> {
        if self.is_complete() {
            self.net_profit_raw.and_then(|s| s.parse::<i128>().ok())
        } else {
            None
        }
    }
}

fn canonical_evidence_item(ev: &OpportunityObservationEvidence<'_>) -> String {
    format!(
        "anchor_hash={}|anchor_id={}|cost_complete={}|net_profit={}|state_complete={}",
        ev.anchor_hash.unwrap_or(""),
        ev.anchor_id.unwrap_or(""),
        ev.cost_complete,
        ev.net_profit_raw.unwrap_or(""),
        ev.state_complete,
    )
}

fn canonical_evidence_digest(evidences: &[OpportunityObservationEvidence<'_>]) -> String {
    let mut items: Vec<String> = evidences.iter().map(canonical_evidence_item).collect();
    items.sort();
    let payload = items.join("||");
    use sha2::{Digest, Sha256};
    let mut hasher = Sha256::new();
    hasher.update(payload.as_bytes());
    format!("{:x}", hasher.finalize())
}

impl Store {
    pub async fn open(path: &str, formal: bool) -> Result<Self> {
        Self::open_with_mode(path, formal, None).await
    }

    pub fn mode(&self) -> Option<&str> {
        self.bound_mode.as_deref()
    }

    pub fn pool(&self) -> &SqlitePool {
        &self.pool
    }

    pub async fn open_with_mode(
        path: &str,
        formal: bool,
        expected_mode: Option<&str>,
    ) -> Result<Self> {
        if let Some(parent) = Path::new(path).parent() {
            tokio::fs::create_dir_all(parent).await?;
        }
        let options = SqliteConnectOptions::new()
            .filename(path)
            .create_if_missing(true)
            .journal_mode(SqliteJournalMode::Wal)
            .synchronous(SqliteSynchronous::Full)
            .foreign_keys(true)
            .busy_timeout(Duration::from_secs(5));
        let pool = SqlitePoolOptions::new()
            .max_connections(1)
            .connect_with(options)
            .await?;
        let version: String = sqlx::query_scalar("SELECT sqlite_version()")
            .fetch_one(&pool)
            .await?;
        if formal && !sqlite_wal_fixed(&version) {
            return Err(AtsError::Unsupported("PATCHED_SQLITE_WAL_VERSION_REQUIRED"));
        }
        sqlx::migrate!("./migrations").run(&pool).await?;

        // Mode isolation check: verify or bind database_metadata data_kind
        let bound_mode: Option<String> =
            sqlx::query_scalar("SELECT value FROM database_metadata WHERE key = 'data_kind'")
                .fetch_optional(&pool)
                .await?;

        let effective_mode = if let Some(bound) = bound_mode {
            if let Some(exp) = expected_mode {
                if bound != exp {
                    return Err(AtsError::Safety("DATABASE_MODE_MISMATCH"));
                }
            }
            Some(bound)
        } else {
            // Check pre-existing runs to infer mode safely or detect corruption
            let kinds: Vec<String> = sqlx::query_scalar("SELECT DISTINCT data_kind FROM runs")
                .fetch_all(&pool)
                .await
                .unwrap_or_default();

            if kinds.len() > 1 {
                return Err(AtsError::Safety("DATABASE_CORRUPT_MIXED_MODE"));
            } else if kinds.len() == 1 {
                let existing = &kinds[0];
                if let Some(exp) = expected_mode {
                    if existing != exp {
                        return Err(AtsError::Safety("DATABASE_MODE_MISMATCH"));
                    }
                }
                sqlx::query("INSERT INTO database_metadata (key, value) VALUES ('data_kind', ?)")
                    .bind(existing)
                    .execute(&pool)
                    .await?;
                Some(existing.clone())
            } else if let Some(exp) = expected_mode {
                sqlx::query("INSERT INTO database_metadata (key, value) VALUES ('data_kind', ?)")
                    .bind(exp)
                    .execute(&pool)
                    .await?;
                Some(exp.to_string())
            } else {
                None
            }
        };

        Ok(Self {
            pool,
            bound_mode: effective_mode,
        })
    }

    pub async fn recover_in_flight_attempts(&self) -> Result<u64> {
        let res = sqlx::query("UPDATE rpc_attempts SET status='CHARGED_UNKNOWN', error_code='CRASH_RECOVERY' WHERE status='RESERVED'")
            .execute(&self.pool)
            .await?;
        Ok(res.rows_affected())
    }

    pub async fn register_provider(
        &self,
        provider_id: &str,
        quota_id: &str,
        rate_id: &str,
        failure_domain: &str,
        capability_status: &str,
    ) -> Result<()> {
        sqlx::query("INSERT INTO providers(provider_id,quota_id,rate_id,failure_domain,capability_status) VALUES(?,?,?,?,?) ON CONFLICT(provider_id) DO UPDATE SET quota_id=excluded.quota_id,rate_id=excluded.rate_id,failure_domain=excluded.failure_domain,capability_status=excluded.capability_status")
            .bind(provider_id)
            .bind(quota_id)
            .bind(rate_id)
            .bind(failure_domain)
            .bind(capability_status)
            .execute(&self.pool)
            .await?;
        Ok(())
    }

    pub async fn update_provider_capability_status(
        &self,
        provider_id: &str,
        capability_status: &str,
    ) -> Result<()> {
        sqlx::query("UPDATE providers SET capability_status=? WHERE provider_id=?")
            .bind(capability_status)
            .bind(provider_id)
            .execute(&self.pool)
            .await?;
        Ok(())
    }

    pub async fn register_quota(&self, q: &Quota) -> Result<()> {
        sqlx::query("INSERT INTO quota_accounts(quota_id,period_id,unit_label,hard_cap_micro_units) VALUES(?,?,?,?) ON CONFLICT DO NOTHING")
            .bind(&q.id).bind(&q.period_id).bind(&q.unit_label).bind(q.hard_cap_micro_units).execute(&self.pool).await?;
        let row = sqlx::query("SELECT unit_label,hard_cap_micro_units FROM quota_accounts WHERE quota_id=? AND period_id=?")
            .bind(&q.id).bind(&q.period_id).fetch_one(&self.pool).await?;
        if row.get::<String, _>("unit_label") != q.unit_label
            || row.get::<i64, _>("hard_cap_micro_units") != q.hard_cap_micro_units
        {
            return Err(AtsError::Config(
                "EXISTING_QUOTA_CANNOT_BE_RESET_OR_RELABELLED",
            ));
        }
        Ok(())
    }

    pub async fn reserve(
        &self,
        q: &Quota,
        provider: &str,
        method: &str,
        cost: i64,
        now: u64,
    ) -> Result<String> {
        if cost < 0 {
            return Err(AtsError::Budget);
        }
        let now: i64 = now.try_into().map_err(|_| AtsError::Config("TIME_RANGE"))?;
        let mut tx = self.pool.begin().await?;
        let changed = sqlx::query("UPDATE quota_accounts SET spent_micro_units=spent_micro_units+? WHERE quota_id=? AND period_id=? AND ?<=hard_cap_micro_units-spent_micro_units")
            .bind(cost).bind(&q.id).bind(&q.period_id).bind(cost).execute(&mut *tx).await?;
        if changed.rows_affected() != 1 {
            return Err(AtsError::Budget);
        }
        let id = uuid::Uuid::new_v4().to_string();
        sqlx::query("INSERT INTO rpc_attempts(id,provider_id,quota_id,period_id,method,cost_micro_units,sent_at_ms,status) VALUES(?,?,?,?,?,?,?,'RESERVED')")
            .bind(&id).bind(provider).bind(&q.id).bind(&q.period_id).bind(method).bind(cost).bind(now).execute(&mut *tx).await?;
        tx.commit().await?; // Charge first. Crashes/errors do not silently refund possibly billable work.
        Ok(id)
    }

    pub async fn finish(
        &self,
        id: &str,
        success: bool,
        code: Option<&str>,
        bytes: usize,
    ) -> Result<()> {
        let now = i64::try_from(crate::wall_ms()).map_err(|_| AtsError::Config("TIME_RANGE"))?;
        let bytes = i64::try_from(bytes).map_err(|_| AtsError::Config("BODY_RANGE"))?;
        sqlx::query("UPDATE rpc_attempts SET status=?,finished_at_ms=?,error_code=?,response_bytes=? WHERE id=?")
            .bind(if success { "OK" } else { "CHARGED_UNKNOWN" }).bind(now).bind(code).bind(bytes).bind(id).execute(&self.pool).await?;
        Ok(())
    }

    pub async fn spent(&self, quota: &str, period: &str) -> Result<i64> {
        Ok(sqlx::query_scalar(
            "SELECT spent_micro_units FROM quota_accounts WHERE quota_id=? AND period_id=?",
        )
        .bind(quota)
        .bind(period)
        .fetch_one(&self.pool)
        .await?)
    }

    pub async fn set_dashboard(&self, payload: &Value) -> Result<()> {
        let run_id = payload
            .get("run_id")
            .and_then(Value::as_str)
            .unwrap_or("default-run");
        let data_kind = payload
            .get("data_kind")
            .and_then(Value::as_str)
            .unwrap_or_else(|| self.mode().unwrap_or("DEMO_SYNTHETIC"));

        // Reject if mode is bound and does not match
        if let Some(m) = self.mode() {
            if m != data_kind {
                return Err(AtsError::Safety("DATABASE_MODE_MISMATCH"));
            }
        }

        let now = i64::try_from(crate::wall_ms()).unwrap_or(0);
        let raw = serde_json::to_string(payload)?;

        let _ = sqlx::query(
            "INSERT INTO runs(run_id, data_kind, status, started_at_ms, config_hash) VALUES(?,?,?,?,'') ON CONFLICT(run_id) DO NOTHING",
        )
        .bind(run_id)
        .bind(data_kind)
        .bind("ACTIVE")
        .bind(now)
        .execute(&self.pool)
        .await;

        sqlx::query(
            "INSERT INTO scoped_dashboard_snapshots(run_id, data_kind, created_at_ms, payload_json) VALUES(?,?,?,?) ON CONFLICT(run_id, data_kind) DO UPDATE SET created_at_ms=excluded.created_at_ms, payload_json=excluded.payload_json",
        )
        .bind(run_id)
        .bind(data_kind)
        .bind(now)
        .bind(&raw)
        .execute(&self.pool)
        .await?;

        let _ = sqlx::query(
            "INSERT INTO dashboard_snapshots(id, payload_json) VALUES(1, ?) ON CONFLICT(id) DO UPDATE SET payload_json=excluded.payload_json",
        )
        .bind(&raw)
        .execute(&self.pool)
        .await;

        Ok(())
    }

    pub async fn dashboard(&self) -> Result<Value> {
        let bound_mode = self.mode();
        let raw: Option<String> = if let Some(m) = bound_mode {
            sqlx::query_scalar(
                "SELECT payload_json FROM scoped_dashboard_snapshots WHERE data_kind=? ORDER BY created_at_ms DESC LIMIT 1",
            )
            .bind(m)
            .fetch_optional(&self.pool)
            .await?
        } else {
            sqlx::query_scalar(
                "SELECT payload_json FROM scoped_dashboard_snapshots ORDER BY created_at_ms DESC LIMIT 1",
            )
            .fetch_optional(&self.pool)
            .await?
        };

        if let Some(s) = raw {
            return Ok(serde_json::from_str(&s)?);
        }

        let legacy: Option<String> =
            sqlx::query_scalar("SELECT payload_json FROM dashboard_snapshots WHERE id=1")
                .fetch_optional(&self.pool)
                .await?;
        if let Some(s) = legacy {
            let v: Value = serde_json::from_str(&s)?;
            if let Some(m) = bound_mode {
                if v.get("data_kind").and_then(Value::as_str) == Some(m) {
                    return Ok(v);
                }
            } else {
                return Ok(v);
            }
        }

        Ok(serde_json::json!({
            "data_kind": bound_mode.unwrap_or("NOT_RUN"),
            "status": "NO_OBSERVATION",
            "live_pnl": null,
            "providers": [],
            "quotas": [],
            "curves": [],
            "coverage": null,
            "message": "No market data has been collected."
        }))
    }

    pub async fn record_provider_latency(&self, provider_id: &str, latency_ms: u64) -> Result<()> {
        let latency_i64 = i64::try_from(latency_ms).unwrap_or(i64::MAX);
        sqlx::query("UPDATE providers SET measured_latency_ms=? WHERE provider_id=?")
            .bind(latency_i64)
            .bind(provider_id)
            .execute(&self.pool)
            .await?;
        Ok(())
    }

    pub async fn record_provider_rate_limit(&self, provider_id: &str) -> Result<()> {
        sqlx::query(
            "UPDATE providers SET rate_limit_events=rate_limit_events+1 WHERE provider_id=?",
        )
        .bind(provider_id)
        .execute(&self.pool)
        .await?;
        Ok(())
    }

    pub async fn record_run(
        &self,
        run_id: &str,
        data_kind: &str,
        status: &str,
        started_at: u64,
        config_hash: &str,
    ) -> Result<()> {
        // Mode isolation check: run's data_kind must match bound database mode
        let bound_mode: Option<String> =
            sqlx::query_scalar("SELECT value FROM database_metadata WHERE key = 'data_kind'")
                .fetch_optional(&self.pool)
                .await?;

        if let Some(bound) = bound_mode {
            if bound != data_kind {
                return Err(AtsError::Safety("RUN_MODE_MISMATCH"));
            }
        } else {
            sqlx::query("INSERT INTO database_metadata (key, value) VALUES ('data_kind', ?)")
                .bind(data_kind)
                .execute(&self.pool)
                .await?;
        }

        let started = i64::try_from(started_at).unwrap_or(0);
        sqlx::query("INSERT INTO runs(run_id,data_kind,status,started_at_ms,live_pnl,config_hash) VALUES(?,?,?,?,NULL,?) ON CONFLICT(run_id) DO UPDATE SET status=excluded.status")
            .bind(run_id)
            .bind(data_kind)
            .bind(status)
            .bind(started)
            .bind(config_hash)
            .execute(&self.pool)
            .await?;
        Ok(())
    }

    pub async fn set_scoped_dashboard(
        &self,
        run_id: &str,
        data_kind: &str,
        payload: &Value,
    ) -> Result<()> {
        if let Some(m) = self.mode() {
            if m != data_kind {
                return Err(AtsError::Safety("DATABASE_MODE_MISMATCH"));
            }
        }
        let now = i64::try_from(crate::wall_ms()).unwrap_or(0);
        let raw = serde_json::to_string(payload)?;
        let _ = sqlx::query(
            "INSERT INTO runs(run_id, data_kind, status, started_at_ms, config_hash) VALUES(?,?,?,?,'') ON CONFLICT(run_id) DO NOTHING",
        )
        .bind(run_id)
        .bind(data_kind)
        .bind("ACTIVE")
        .bind(now)
        .execute(&self.pool)
        .await;

        sqlx::query(
            "INSERT INTO scoped_dashboard_snapshots(run_id, data_kind, created_at_ms, payload_json) VALUES(?,?,?,?) ON CONFLICT(run_id, data_kind) DO UPDATE SET created_at_ms=excluded.created_at_ms, payload_json=excluded.payload_json",
        )
        .bind(run_id)
        .bind(data_kind)
        .bind(now)
        .bind(&raw)
        .execute(&self.pool)
        .await?;

        Ok(())
    }

    pub async fn get_scoped_dashboard(
        &self,
        run_id: &str,
        data_kind: &str,
    ) -> Result<Option<Value>> {
        if let Some(m) = self.mode() {
            if m != data_kind {
                return Err(AtsError::Safety("DATABASE_MODE_MISMATCH"));
            }
        }
        let raw: Option<String> = sqlx::query_scalar(
            "SELECT payload_json FROM scoped_dashboard_snapshots WHERE run_id=? AND data_kind=?",
        )
        .bind(run_id)
        .bind(data_kind)
        .fetch_optional(&self.pool)
        .await?;
        match raw {
            Some(s) => Ok(Some(serde_json::from_str(&s)?)),
            None => Ok(None),
        }
    }

    pub async fn process_opportunity_observation(
        &self,
        run_id: &str,
        route_hash: &str,
        block_number: u64,
        observed_at_ms: u64,
        evidences: &[OpportunityObservationEvidence<'_>],
    ) -> Result<Option<String>> {
        let block_i64 = i64::try_from(block_number).unwrap_or(0);
        let obs_ms_i64 = i64::try_from(observed_at_ms).unwrap_or(0);

        let mut tx = self.pool.begin().await?;

        // Opportunity evidence completeness: verify anchor_id exists in state_anchors with matching full block_hash before transition
        for ev in evidences {
            if ev.is_complete() {
                let aid = ev.anchor_id.unwrap();
                let ahash = ev.anchor_hash.unwrap();
                let db_hash: Option<String> =
                    sqlx::query_scalar("SELECT block_hash FROM state_anchors WHERE anchor_id = ?")
                        .bind(aid)
                        .fetch_optional(&mut *tx)
                        .await?;

                match db_hash {
                    Some(ref h) if h.eq_ignore_ascii_case(ahash) => {}
                    _ => {
                        return Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR"));
                    }
                }
            }
        }

        // Deterministic eligibility calculation:
        // - Incomplete evidence neither opens nor closes a window.
        // - Positive requires at least one complete evidence with net_profit > 0.
        // - Complete non-positive requires all evidences to be complete and all net_profit <= 0,
        //   with at least one evidence present.
        let is_positive = evidences
            .iter()
            .any(|e| e.parsed_profit().map(|p| p > 0).unwrap_or(false));

        let is_complete_nonpositive = !evidences.is_empty()
            && evidences.iter().all(|e| e.is_complete())
            && evidences
                .iter()
                .all(|e| e.parsed_profit().map(|p| p <= 0).unwrap_or(false));

        let classification_str = if is_positive {
            "POSITIVE"
        } else if is_complete_nonpositive {
            "COMPLETE_NONPOSITIVE"
        } else {
            "INCOMPLETE"
        };

        let current_digest = canonical_evidence_digest(evidences);

        // Check the durable append-only opportunity observation ledger
        let ledger_row = sqlx::query(
            "SELECT observed_at_ms, classification, evidence_digest FROM opportunity_observation_ledger WHERE run_id = ? AND route_hash = ? AND block_number = ?",
        )
        .bind(run_id)
        .bind(route_hash)
        .bind(block_i64)
        .fetch_optional(&mut *tx)
        .await?;

        if let Some(r) = ledger_row {
            let ex_ms: i64 = r.get("observed_at_ms");
            let ex_cls: String = r.get("classification");
            let ex_dig: String = r.get("evidence_digest");

            if ex_ms != obs_ms_i64 || ex_cls != classification_str || ex_dig != current_digest {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }

            // On exact repeat: no-op / idempotent
            if is_positive {
                let win_id: Option<String> = sqlx::query_scalar(
                    "SELECT window_id FROM opportunity_windows WHERE run_id = ? AND route_hash = ? AND ? >= start_block AND ? <= end_block",
                )
                .bind(run_id)
                .bind(route_hash)
                .bind(block_i64)
                .bind(block_i64)
                .fetch_optional(&mut *tx)
                .await?;
                return Ok(win_id);
            } else {
                return Ok(None);
            }
        }

        let open_row = sqlx::query(
            "SELECT window_id, start_block, end_block, first_seen_at_ms, last_seen_at_ms, sample_count FROM opportunity_windows WHERE run_id = ? AND route_hash = ? AND status = 'OPEN'",
        )
        .bind(run_id)
        .bind(route_hash)
        .fetch_optional(&mut *tx)
        .await?;

        let assigned_window_id: Option<String>;

        if let Some(r) = open_row {
            let win_id: String = r.get("window_id");
            let end_b: i64 = r.get("end_block");
            let last_ms: i64 = r.get("last_seen_at_ms");
            let count: i64 = r.get("sample_count");

            if block_i64 < end_b || obs_ms_i64 < last_ms {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }

            if is_positive {
                let new_count = count + 1;
                sqlx::query(
                    "UPDATE opportunity_windows SET end_block = ?, last_seen_at_ms = ?, sample_count = ? WHERE window_id = ?",
                )
                .bind(block_i64)
                .bind(obs_ms_i64)
                .bind(new_count)
                .bind(&win_id)
                .execute(&mut *tx)
                .await?;

                assigned_window_id = Some(win_id);
            } else if is_complete_nonpositive {
                sqlx::query(
                    "UPDATE opportunity_windows SET status = 'CLOSED', close_block = ?, closed_at_ms = ?, close_reason = 'OPPORTUNITY_EXPIRED_NON_POSITIVE' WHERE window_id = ?",
                )
                .bind(block_i64)
                .bind(obs_ms_i64)
                .bind(&win_id)
                .execute(&mut *tx)
                .await?;

                assigned_window_id = None;
            } else {
                // Incomplete evidence neither opens nor closes a window
                assigned_window_id = None;
            }
        } else {
            // Check if any closed window exists with block_number >= this block
            let max_closed: Option<(Option<i64>, Option<i64>)> = sqlx::query_as(
                "SELECT MAX(CASE WHEN close_block IS NOT NULL THEN close_block ELSE end_block END), MAX(CASE WHEN closed_at_ms IS NOT NULL THEN closed_at_ms ELSE last_seen_at_ms END) FROM opportunity_windows WHERE run_id = ? AND route_hash = ?",
            )
            .bind(run_id)
            .bind(route_hash)
            .fetch_optional(&mut *tx)
            .await?;

            if let Some((Some(max_b), Some(max_ms))) = max_closed {
                if block_i64 <= max_b || obs_ms_i64 < max_ms {
                    return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
                }
            }

            if is_positive {
                let max_seq: Option<i64> = sqlx::query_scalar(
                    "SELECT MAX(window_seq) FROM opportunity_windows WHERE run_id = ? AND route_hash = ?",
                )
                .bind(run_id)
                .bind(route_hash)
                .fetch_one(&mut *tx)
                .await?;
                let next_seq = max_seq.unwrap_or(0) + 1;

                let new_win_id = format!("{}:{}:seq{}", run_id, route_hash, next_seq);
                sqlx::query(
                    "INSERT INTO opportunity_windows (
                        window_id, run_id, route_hash, window_seq,
                        start_block, end_block, status,
                        first_seen_at_ms, last_seen_at_ms, sample_count,
                        close_block, closed_at_ms, close_reason
                    ) VALUES (?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, 1, NULL, NULL, NULL)",
                )
                .bind(&new_win_id)
                .bind(run_id)
                .bind(route_hash)
                .bind(next_seq)
                .bind(block_i64)
                .bind(block_i64)
                .bind(obs_ms_i64)
                .bind(obs_ms_i64)
                .execute(&mut *tx)
                .await?;

                assigned_window_id = Some(new_win_id);
            } else {
                assigned_window_id = None;
            }
        }

        // Record in the durable append-only opportunity observation ledger
        sqlx::query(
            "INSERT INTO opportunity_observation_ledger (run_id, route_hash, block_number, observed_at_ms, classification, evidence_digest) VALUES (?, ?, ?, ?, ?, ?)",
        )
        .bind(run_id)
        .bind(route_hash)
        .bind(block_i64)
        .bind(obs_ms_i64)
        .bind(classification_str)
        .bind(&current_digest)
        .execute(&mut *tx)
        .await?;

        tx.commit().await?;
        Ok(assigned_window_id)
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn save_quote_sample(
        &self,
        sample_id: &str,
        window_id: Option<&str>,
        run_id: &str,
        route_hash: &str,
        block_number: u64,
        input_amount_raw: &str,
        output_amount_raw: &str,
        cost_micro_units: Option<u64>,
        net_profit_raw: Option<&str>,
        anchor_id: Option<&str>,
        anchor_hash: Option<&str>,
        state_time_ms: Option<u64>,
        evidence_status: &str,
        created_at_ms: u64,
    ) -> Result<bool> {
        let aid = match anchor_id {
            Some(a) if !a.trim().is_empty() => a,
            _ => return Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR")),
        };
        let ahash = match anchor_hash {
            Some(h) if !h.trim().is_empty() => h,
            _ => return Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR")),
        };

        // Store verification: anchor must exist in state_anchors and block_hash must match
        let anchor_row: Option<String> =
            sqlx::query_scalar("SELECT block_hash FROM state_anchors WHERE anchor_id = ?")
                .bind(aid)
                .fetch_optional(&self.pool)
                .await?;

        match anchor_row {
            Some(ref bh) if bh == ahash => {}
            _ => return Err(AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR")),
        }

        let block_i64 = i64::try_from(block_number).unwrap_or(0);
        let cost_i64 = cost_micro_units.map(|c| i64::try_from(c).unwrap_or(0));
        let state_time_i64 = state_time_ms.map(|t| i64::try_from(t).unwrap_or(0));
        let created_i64 = i64::try_from(created_at_ms).unwrap_or(0);

        let existing = sqlx::query(
            "SELECT window_id, run_id, route_hash, block_number, input_amount_raw, output_amount_raw, cost_micro_units, net_profit_raw, anchor_id, anchor_hash, state_time_ms, evidence_status, created_at_ms FROM opportunity_quote_samples WHERE sample_id = ?",
        )
        .bind(sample_id)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(r) = existing {
            let ex_win: Option<String> = r.get("window_id");
            let ex_run: String = r.get("run_id");
            let ex_route: String = r.get("route_hash");
            let ex_block: i64 = r.get("block_number");
            let ex_in: String = r.get("input_amount_raw");
            let ex_out: String = r.get("output_amount_raw");
            let ex_cost: Option<i64> = r.get("cost_micro_units");
            let ex_net: Option<String> = r.get("net_profit_raw");
            let ex_anchor_id: Option<String> = r.get("anchor_id");
            let ex_anchor_hash: Option<String> = r.get("anchor_hash");
            let ex_state_time: Option<i64> = r.get("state_time_ms");
            let ex_status: String = r.get("evidence_status");
            let ex_created: i64 = r.get("created_at_ms");

            if ex_win.as_deref() == window_id
                && ex_run == run_id
                && ex_route.eq_ignore_ascii_case(route_hash)
                && ex_block == block_i64
                && ex_in == input_amount_raw
                && ex_out == output_amount_raw
                && ex_cost == cost_i64
                && ex_net.as_deref() == net_profit_raw
                && ex_anchor_id.as_deref() == anchor_id
                && ex_anchor_hash.as_deref() == anchor_hash
                && ex_state_time == state_time_i64
                && ex_status == evidence_status
                && ex_created == created_i64
            {
                return Ok(true);
            } else {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }
        }

        // Store validation: enforce (window_id, run_id, route_hash) consistency for new samples
        if let Some(win) = window_id {
            let win_matches: Option<bool> = sqlx::query_scalar(
                "SELECT 1 FROM opportunity_windows WHERE window_id = ? AND run_id = ? AND route_hash = ?",
            )
            .bind(win)
            .bind(run_id)
            .bind(route_hash)
            .fetch_optional(&self.pool)
            .await?;

            if win_matches.is_none() {
                return Err(AtsError::Unsupported("QUOTE_SAMPLE_WINDOW_MISMATCH"));
            }
        }

        let res = sqlx::query(
            "INSERT INTO opportunity_quote_samples(
                sample_id, window_id, run_id, route_hash, block_number,
                input_amount_raw, output_amount_raw, cost_micro_units,
                net_profit_raw, anchor_id, anchor_hash, state_time_ms,
                evidence_status, created_at_ms
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        )
        .bind(sample_id)
        .bind(window_id)
        .bind(run_id)
        .bind(route_hash)
        .bind(block_i64)
        .bind(input_amount_raw)
        .bind(output_amount_raw)
        .bind(cost_i64)
        .bind(net_profit_raw)
        .bind(anchor_id)
        .bind(anchor_hash)
        .bind(state_time_i64)
        .bind(evidence_status)
        .bind(created_i64)
        .execute(&self.pool)
        .await
        .map_err(|e| {
            if let sqlx::Error::Database(ref db_err) = e {
                let msg = db_err.message();
                if msg.contains("QUOTE_SAMPLE_WINDOW_MISMATCH") {
                    return AtsError::Unsupported("QUOTE_SAMPLE_WINDOW_MISMATCH");
                }
                if msg.contains("UNVERIFIED_STATE_ANCHOR") {
                    return AtsError::Unsupported("UNVERIFIED_STATE_ANCHOR");
                }
            }
            AtsError::from(e)
        })?;

        Ok(res.rows_affected() > 0)
    }

    pub async fn count_quote_samples(&self, run_id: &str) -> Result<u64> {
        let count: i64 =
            sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_quote_samples WHERE run_id = ?")
                .bind(run_id)
                .fetch_one(&self.pool)
                .await?;
        Ok(u64::try_from(count).unwrap_or(0))
    }

    pub async fn count_opportunity_windows(&self, run_id: &str) -> Result<u64> {
        let count: i64 =
            sqlx::query_scalar("SELECT COUNT(*) FROM opportunity_windows WHERE run_id = ?")
                .bind(run_id)
                .fetch_one(&self.pool)
                .await?;
        Ok(u64::try_from(count).unwrap_or(0))
    }

    pub async fn count_episodes(&self, run_id: &str) -> Result<u64> {
        let count: i64 = sqlx::query_scalar("SELECT COUNT(*) FROM episodes WHERE run_id = ?")
            .bind(run_id)
            .fetch_one(&self.pool)
            .await?;
        Ok(u64::try_from(count).unwrap_or(0))
    }

    pub async fn finish_run(&self, run_id: &str, status: &str, stop_at_ms: u64) -> Result<()> {
        let stop_i64 = i64::try_from(stop_at_ms).unwrap_or(0);
        sqlx::query("UPDATE runs SET status=?, stop_at_ms=? WHERE run_id=?")
            .bind(status)
            .bind(stop_i64)
            .bind(run_id)
            .execute(&self.pool)
            .await?;
        Ok(())
    }

    pub async fn get_run(&self, run_id: &str) -> Result<Option<Value>> {
        let row = sqlx::query(
            "SELECT run_id, data_kind, status, started_at_ms, stop_at_ms, live_pnl, config_hash FROM runs WHERE run_id=?",
        )
        .bind(run_id)
        .fetch_optional(&self.pool)
        .await?;
        Ok(row.map(|r| {
            json!({
                "run_id": r.get::<String, _>("run_id"),
                "data_kind": r.get::<String, _>("data_kind"),
                "status": r.get::<String, _>("status"),
                "started_at_ms": r.get::<Option<i64>, _>("started_at_ms"),
                "stop_at_ms": r.get::<Option<i64>, _>("stop_at_ms"),
                "live_pnl": r.get::<Option<String>, _>("live_pnl"),
                "config_hash": r.get::<String, _>("config_hash"),
            })
        }))
    }

    pub async fn save_state_anchor(
        &self,
        anchor: &Anchor,
        source_agreement: &str,
        received_at_ms: u64,
        knowledge_ready_at_ms: u64,
    ) -> Result<()> {
        anchor.validate()?;
        let anchor_id = anchor.anchor_id();
        let chain_id = i64::try_from(anchor.chain_id).unwrap_or(4663);
        let block_num = i64::try_from(anchor.block_number).unwrap_or(0);
        let recv = i64::try_from(received_at_ms).unwrap_or(0);
        let ready = i64::try_from(knowledge_ready_at_ms).unwrap_or(0);
        let complete = if anchor.complete_prefix { 1 } else { 0 };

        let existing = sqlx::query(
            "SELECT chain_id, block_number, block_hash, source_agreement, complete_prefix, received_at_ms, knowledge_ready_at_ms FROM state_anchors WHERE anchor_id = ?",
        )
        .bind(&anchor_id)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(r) = existing {
            let ex_chain: i64 = r.get("chain_id");
            let ex_num: i64 = r.get("block_number");
            let ex_hash: String = r.get("block_hash");
            let ex_agr: String = r.get("source_agreement");
            let ex_recv: i64 = r.get("received_at_ms");
            let ex_ready: i64 = r.get("knowledge_ready_at_ms");
            if ex_chain == chain_id
                && ex_num == block_num
                && ex_hash.eq_ignore_ascii_case(&anchor.block_hash)
                && ex_agr == source_agreement
                && ex_recv == recv
                && ex_ready == ready
            {
                return Ok(());
            } else {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }
        }

        sqlx::query("INSERT INTO state_anchors(anchor_id,chain_id,block_number,block_hash,source_agreement,complete_prefix,received_at_ms,knowledge_ready_at_ms) VALUES(?,?,?,?,?,?,?,?)")
            .bind(&anchor_id)
            .bind(chain_id)
            .bind(block_num)
            .bind(&anchor.block_hash)
            .bind(source_agreement)
            .bind(complete)
            .bind(recv)
            .bind(ready)
            .execute(&self.pool)
            .await?;
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn save_episode(
        &self,
        episode_id: &str,
        run_id: &str,
        route_hash: &str,
        base_token_address: &str,
        amount_in_raw: &str,
        evidence_grade: &str,
        amount_out_raw: Option<&str>,
        reason: Option<&str>,
    ) -> Result<()> {
        let existing = sqlx::query(
            "SELECT run_id, route_hash, base_token_address, amount_in_raw, evidence_grade, amount_out_raw, reason FROM episodes WHERE episode_id = ?",
        )
        .bind(episode_id)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(r) = existing {
            let ex_run: String = r.get("run_id");
            let ex_route: String = r.get("route_hash");
            let ex_tok: String = r.get("base_token_address");
            let ex_in: String = r.get("amount_in_raw");
            let ex_gr: String = r.get("evidence_grade");
            let ex_out: Option<String> = r.get("amount_out_raw");
            let ex_reas: Option<String> = r.get("reason");

            if ex_run == run_id
                && ex_route.eq_ignore_ascii_case(route_hash)
                && ex_tok.eq_ignore_ascii_case(base_token_address)
                && ex_in == amount_in_raw
                && ex_gr == evidence_grade
                && ex_out.as_deref() == amount_out_raw
                && ex_reas.as_deref() == reason
            {
                return Ok(());
            } else {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }
        }

        sqlx::query("INSERT INTO episodes(episode_id,run_id,route_hash,base_token_address,amount_in_raw,evidence_grade,amount_out_raw,reason) VALUES(?,?,?,?,?,?,?,?)")
            .bind(episode_id)
            .bind(run_id)
            .bind(route_hash)
            .bind(base_token_address)
            .bind(amount_in_raw)
            .bind(evidence_grade)
            .bind(amount_out_raw)
            .bind(reason)
            .execute(&self.pool)
            .await?;
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn save_curve_point(
        &self,
        episode_id: &str,
        view: &str,
        horizon_ms: u64,
        status: &str,
        reason: Option<&str>,
        profit_lower_raw: Option<&str>,
        profit_upper_raw: Option<&str>,
        selected_anchor_id: Option<&str>,
        target_time_ms: Option<u64>,
        actual_state_time_ms: Option<u64>,
        knowledge_ready_at_ms: Option<u64>,
        boot_id: Option<&str>,
        source_resolution: Option<&str>,
    ) -> Result<()> {
        if status == "OK" {
            if selected_anchor_id.is_none()
                || target_time_ms.is_none()
                || actual_state_time_ms.is_none()
                || knowledge_ready_at_ms.is_none()
                || boot_id.is_none_or(|s| s.is_empty())
                || source_resolution.is_none_or(|s| s.is_empty())
                || profit_lower_raw.is_none()
            {
                return Err(AtsError::Unsupported("INVALID_CURVE_POINT_OK_EVIDENCE"));
            }
            if let (Some(ready), Some(target)) = (knowledge_ready_at_ms, target_time_ms) {
                if ready > target {
                    return Err(AtsError::Unsupported("FUTURE_KNOWLEDGE_OK_POINT"));
                }
            }
        } else if status == "UNKNOWN"
            && (reason.is_none_or(|s| s.is_empty())
                || profit_lower_raw.is_some()
                || profit_upper_raw.is_some())
        {
            return Err(AtsError::Unsupported(
                "INVALID_CURVE_POINT_UNKNOWN_EVIDENCE",
            ));
        }

        let h_i64 = i64::try_from(horizon_ms).unwrap_or(0);
        let target_i64 = target_time_ms.map(|t| i64::try_from(t).unwrap_or(0));
        let actual_state_i64 = actual_state_time_ms.map(|t| i64::try_from(t).unwrap_or(0));
        let ready_i64 = knowledge_ready_at_ms.map(|t| i64::try_from(t).unwrap_or(0));

        let existing = sqlx::query(
            "SELECT status, reason, profit_lower_raw, profit_upper_raw, selected_anchor_id, target_time_ms, actual_state_time_ms, knowledge_ready_at_ms, boot_id, source_resolution FROM curve_points WHERE episode_id = ? AND view = ? AND horizon_ms = ?",
        )
        .bind(episode_id)
        .bind(view)
        .bind(h_i64)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(r) = existing {
            let ex_stat: String = r.get("status");
            let ex_reas: Option<String> = r.get("reason");
            let ex_lower: Option<String> = r.get("profit_lower_raw");
            let ex_upper: Option<String> = r.get("profit_upper_raw");
            let ex_anchor: Option<String> = r.get("selected_anchor_id");
            let ex_target: Option<i64> = r.get("target_time_ms");
            let ex_state: Option<i64> = r.get("actual_state_time_ms");
            let ex_ready: Option<i64> = r.get("knowledge_ready_at_ms");
            let ex_boot: Option<String> = r.get("boot_id");
            let ex_res: Option<String> = r.get("source_resolution");

            if ex_stat == status
                && ex_reas.as_deref() == reason
                && ex_lower.as_deref() == profit_lower_raw
                && ex_upper.as_deref() == profit_upper_raw
                && ex_anchor.as_deref() == selected_anchor_id
                && ex_target == target_i64
                && ex_state == actual_state_i64
                && ex_ready == ready_i64
                && ex_boot.as_deref() == boot_id
                && ex_res.as_deref() == source_resolution
            {
                return Ok(());
            } else {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }
        }

        sqlx::query(
            "INSERT INTO curve_points(episode_id,view,horizon_ms,status,reason,profit_lower_raw,profit_upper_raw,selected_anchor_id,target_time_ms,actual_state_time_ms,knowledge_ready_at_ms,boot_id,source_resolution) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        )
        .bind(episode_id)
        .bind(view)
        .bind(h_i64)
        .bind(status)
        .bind(reason)
        .bind(profit_lower_raw)
        .bind(profit_upper_raw)
        .bind(selected_anchor_id)
        .bind(target_i64)
        .bind(actual_state_i64)
        .bind(ready_i64)
        .bind(boot_id)
        .bind(source_resolution)
        .execute(&self.pool)
        .await
        .map_err(|e| {
            if let sqlx::Error::Database(ref db_err) = e {
                let msg = db_err.message();
                if msg.contains("FUTURE_KNOWLEDGE_OK_POINT") {
                    return AtsError::Unsupported("FUTURE_KNOWLEDGE_OK_POINT");
                }
            }
            AtsError::from(e)
        })?;
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn save_capital_event(
        &self,
        event_id: &str,
        run_id: &str,
        episode_id: &str,
        amount_in_raw: &str,
        selected_at_ms: u64,
        release_at_ms: u64,
        base_token_address: &str,
        scenario_id: &str,
    ) -> Result<()> {
        if event_id.trim().is_empty()
            || run_id.trim().is_empty()
            || episode_id.trim().is_empty()
            || base_token_address.trim().is_empty()
            || scenario_id.trim().is_empty()
        {
            return Err(AtsError::Config("EMPTY_MANDATORY_FIELD"));
        }

        // Validate canonical amount
        crate::models::Amount::parse(amount_in_raw)?;

        let sel = i64::try_from(selected_at_ms).unwrap_or(0);
        let rel = i64::try_from(release_at_ms).unwrap_or(1);

        let mut tx = self.pool.begin().await?;

        // 1. Enforce scenario consistency: scenario exists, scenario.run_id == run_id, scenario.base_token == base_token
        let sc_row = sqlx::query(
            "SELECT run_id, base_token_address FROM capital_scenarios WHERE scenario_id = ?",
        )
        .bind(scenario_id)
        .fetch_optional(&mut *tx)
        .await?;

        let (sc_run, sc_tok): (String, String) = match sc_row {
            Some(sc) => (sc.get("run_id"), sc.get("base_token_address")),
            None => return Err(AtsError::Unsupported("CAPITAL_EVENT_SCENARIO_MISMATCH")),
        };

        if sc_run != run_id || !sc_tok.eq_ignore_ascii_case(base_token_address) {
            return Err(AtsError::Unsupported("CAPITAL_EVENT_SCENARIO_MISMATCH"));
        }

        // 2. Enforce episode consistency: episode exists, episode.run_id == run_id, episode.base_token == base_token
        let ep_row =
            sqlx::query("SELECT run_id, base_token_address FROM episodes WHERE episode_id = ?")
                .bind(episode_id)
                .fetch_optional(&mut *tx)
                .await?;

        let (ep_run, ep_tok): (String, String) = match ep_row {
            Some(ep) => (ep.get("run_id"), ep.get("base_token_address")),
            None => return Err(AtsError::Unsupported("CAPITAL_EVENT_SCENARIO_MISMATCH")),
        };

        if ep_run != run_id || !ep_tok.eq_ignore_ascii_case(base_token_address) {
            return Err(AtsError::Unsupported("CAPITAL_EVENT_SCENARIO_MISMATCH"));
        }

        // 3. Existing capital event idempotency and conflict check
        let existing = sqlx::query(
            "SELECT run_id, episode_id, amount_in_raw, selected_at_ms, release_at_ms, base_token_address, scenario_id FROM capital_events WHERE event_id = ?",
        )
        .bind(event_id)
        .fetch_optional(&mut *tx)
        .await?;

        if let Some(r) = existing {
            let ex_run: String = r.get("run_id");
            let ex_ep: String = r.get("episode_id");
            let ex_amt: String = r.get("amount_in_raw");
            let ex_sel: i64 = r.get("selected_at_ms");
            let ex_rel: i64 = r.get("release_at_ms");
            let ex_tok: String = r.get("base_token_address");
            let ex_sc: Option<String> = r.get("scenario_id");

            if ex_run == run_id
                && ex_ep == episode_id
                && ex_amt == amount_in_raw
                && ex_sel == sel
                && ex_rel == rel
                && ex_tok.eq_ignore_ascii_case(base_token_address)
                && ex_sc.as_deref() == Some(scenario_id)
            {
                return Ok(());
            } else {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }
        }

        sqlx::query(
            "INSERT INTO capital_events(event_id,run_id,episode_id,amount_in_raw,selected_at_ms,release_at_ms,scenario_only,base_token_address,scenario_id) VALUES(?,?,?,?,?,?,1,?,?)",
        )
        .bind(event_id)
        .bind(run_id)
        .bind(episode_id)
        .bind(amount_in_raw)
        .bind(sel)
        .bind(rel)
        .bind(base_token_address)
        .bind(scenario_id)
        .execute(&mut *tx)
        .await
        .map_err(|e| {
            if let sqlx::Error::Database(ref db_err) = e {
                let msg = db_err.message();
                if msg.contains("CAPITAL_EVENT_SCENARIO_MISMATCH")
                    || msg.contains("CAPITAL_EVENT_SCENARIO_REQUIRED")
                {
                    return AtsError::Unsupported("CAPITAL_EVENT_SCENARIO_MISMATCH");
                }
            }
            AtsError::from(e)
        })?;

        tx.commit().await?;
        Ok(())
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn save_capital_event_with_scenario(
        &self,
        event_id: &str,
        run_id: &str,
        episode_id: &str,
        amount_in_raw: &str,
        selected_at_ms: u64,
        release_at_ms: u64,
        base_token_address: &str,
        scenario_id: &str,
    ) -> Result<()> {
        self.save_capital_event(
            event_id,
            run_id,
            episode_id,
            amount_in_raw,
            selected_at_ms,
            release_at_ms,
            base_token_address,
            scenario_id,
        )
        .await
    }

    pub async fn save_capital_scenario(
        &self,
        scenario: &crate::scheduler::CapitalScenarioRecord,
    ) -> Result<()> {
        crate::models::Amount::parse(&scenario.initial_capital_raw)?;
        if scenario.base_token_address.trim().is_empty() {
            return Err(AtsError::Config("EMPTY_BASE_TOKEN_ADDRESS"));
        }

        // Check if an existing scenario matches the tier (run_id, base_token_address, initial_capital_raw, lock_model)
        let existing_tier = sqlx::query(
            "SELECT scenario_id FROM capital_scenarios WHERE run_id = ? AND base_token_address = ? AND initial_capital_raw = ? AND lock_model = ?",
        )
        .bind(&scenario.run_id)
        .bind(&scenario.base_token_address)
        .bind(&scenario.initial_capital_raw)
        .bind(&scenario.lock_model)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(r) = existing_tier {
            let ex_sc_id: String = r.get("scenario_id");
            if ex_sc_id != scenario.scenario_id {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }
        }

        let existing = sqlx::query(
            "SELECT run_id, base_token_address, initial_capital_raw, lock_model, turnover_total, turnover_per_day, capital_utilization_amount_time, time_idle_no_position_ms, scheduled_count, completed_count, unfinished_count, right_censored_count, unfinished_amount_raw, completed_input_raw, conflict_count, observed_ms, status FROM capital_scenarios WHERE scenario_id = ?",
        )
        .bind(&scenario.scenario_id)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(r) = existing {
            let ex_run: String = r.get("run_id");
            let ex_token: String = r.get("base_token_address");
            let ex_cap: String = r.get("initial_capital_raw");
            let ex_model: String = r.get("lock_model");
            let ex_turn_tot: Option<f64> = r.get("turnover_total");
            let ex_turn_day: Option<f64> = r.get("turnover_per_day");
            let ex_util: Option<f64> = r.get("capital_utilization_amount_time");
            let ex_idle: Option<i64> = r.get("time_idle_no_position_ms");
            let ex_sched: i64 = r.get("scheduled_count");
            let ex_comp: i64 = r.get("completed_count");
            let ex_unfin: i64 = r.get("unfinished_count");
            let ex_rc: i64 = r.get("right_censored_count");
            let ex_unfin_amt: Option<String> = r.get("unfinished_amount_raw");
            let ex_comp_amt: Option<String> = r.get("completed_input_raw");
            let ex_conf: i64 = r.get("conflict_count");
            let ex_obs: i64 = r.get("observed_ms");
            let ex_status: String = r.get("status");

            let float_match = |a: Option<f64>, b: Option<f64>| match (a, b) {
                (Some(x), Some(y)) => (x - y).abs() < 1e-9,
                (None, None) => true,
                _ => false,
            };

            if ex_run == scenario.run_id
                && ex_token == scenario.base_token_address
                && ex_cap == scenario.initial_capital_raw
                && ex_model == scenario.lock_model
                && float_match(ex_turn_tot, scenario.turnover_total)
                && float_match(ex_turn_day, scenario.turnover_per_day)
                && float_match(ex_util, scenario.capital_utilization_amount_time)
                && ex_idle == scenario.time_idle_no_position_ms.map(|t| t as i64)
                && ex_sched == scenario.scheduled_count as i64
                && ex_comp == scenario.completed_count as i64
                && ex_unfin == scenario.unfinished_count as i64
                && ex_rc == scenario.right_censored_count as i64
                && ex_unfin_amt.as_deref() == Some(scenario.unfinished_amount_raw.as_str())
                && ex_comp_amt.as_deref() == Some(scenario.completed_input_raw.as_str())
                && ex_conf == scenario.conflict_count as i64
                && ex_obs == scenario.observed_ms as i64
                && ex_status == scenario.status
            {
                return Ok(());
            } else {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }
        }

        sqlx::query(
            "INSERT INTO capital_scenarios (
                scenario_id, run_id, base_token_address, initial_capital_raw,
                lock_model, turnover_total, turnover_per_day,
                capital_utilization_amount_time, time_idle_no_position_ms,
                scheduled_count, completed_count, unfinished_count,
                right_censored_count, unfinished_amount_raw, completed_input_raw,
                conflict_count, observed_ms, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        )
        .bind(&scenario.scenario_id)
        .bind(&scenario.run_id)
        .bind(&scenario.base_token_address)
        .bind(&scenario.initial_capital_raw)
        .bind(&scenario.lock_model)
        .bind(scenario.turnover_total)
        .bind(scenario.turnover_per_day)
        .bind(scenario.capital_utilization_amount_time)
        .bind(scenario.time_idle_no_position_ms.map(|t| t as i64))
        .bind(scenario.scheduled_count as i64)
        .bind(scenario.completed_count as i64)
        .bind(scenario.unfinished_count as i64)
        .bind(scenario.right_censored_count as i64)
        .bind(&scenario.unfinished_amount_raw)
        .bind(&scenario.completed_input_raw)
        .bind(scenario.conflict_count as i64)
        .bind(scenario.observed_ms as i64)
        .bind(&scenario.status)
        .execute(&self.pool)
        .await
        .map_err(|e| {
            if let sqlx::Error::Database(ref db_err) = e {
                if db_err.message().contains("UNIQUE constraint failed") {
                    return AtsError::Unsupported("EVIDENCE_CONFLICT");
                }
            }
            AtsError::from(e)
        })?;

        Ok(())
    }

    pub async fn save_evidence_file(
        &self,
        evidence_id: &str,
        relative_path: &str,
        sha256: &str,
        bytes: i64,
        kind: &str,
    ) -> Result<()> {
        if sha256.len() != 64 || !sha256.chars().all(|c| c.is_ascii_hexdigit()) {
            return Err(AtsError::Config("INVALID_SHA256"));
        }
        let normalized_sha256 = sha256.to_ascii_lowercase();

        let existing = sqlx::query(
            "SELECT relative_path, sha256, bytes, kind FROM evidence_files WHERE evidence_id = ?",
        )
        .bind(evidence_id)
        .fetch_optional(&self.pool)
        .await?;

        if let Some(r) = existing {
            let ex_path: String = r.get("relative_path");
            let ex_sha: String = r.get("sha256");
            let ex_bytes: i64 = r.get("bytes");
            let ex_kind: String = r.get("kind");
            if ex_path == relative_path
                && ex_sha.eq_ignore_ascii_case(&normalized_sha256)
                && ex_bytes == bytes
                && ex_kind == kind
            {
                return Ok(());
            } else {
                return Err(AtsError::Unsupported("EVIDENCE_CONFLICT"));
            }
        }

        sqlx::query(
            "INSERT INTO evidence_files(evidence_id,relative_path,sha256,bytes,kind) VALUES(?,?,?,?,?)",
        )
        .bind(evidence_id)
        .bind(relative_path)
        .bind(&normalized_sha256)
        .bind(bytes)
        .bind(kind)
        .execute(&self.pool)
        .await?;
        Ok(())
    }

    pub async fn get_evidence_file(&self, evidence_id: &str) -> Result<Option<(String, String)>> {
        let row =
            sqlx::query("SELECT relative_path, sha256 FROM evidence_files WHERE evidence_id=?")
                .bind(evidence_id)
                .fetch_optional(&self.pool)
                .await?;
        Ok(row.map(|r| (r.get("relative_path"), r.get("sha256"))))
    }

    pub async fn save_audit_event(&self, code: &str, safe_json: &Value) -> Result<()> {
        let event_id = uuid::Uuid::new_v4().to_string();
        let now = i64::try_from(crate::wall_ms()).unwrap_or(0);
        let payload_str = serde_json::to_string(safe_json)?;
        sqlx::query(
            "INSERT INTO audit_events(event_id,created_at_ms,code,safe_json) VALUES(?,?,?,?)",
        )
        .bind(event_id)
        .bind(now)
        .bind(code)
        .bind(payload_str)
        .execute(&self.pool)
        .await?;
        Ok(())
    }

    // Query APIs for REST endpoints
    pub async fn get_providers(&self) -> Result<Vec<Value>> {
        let rows = sqlx::query("SELECT provider_id, quota_id, rate_id, failure_domain, capability_status, measured_latency_ms, rate_limit_events FROM providers")
            .fetch_all(&self.pool)
            .await?;
        let mut list = Vec::new();
        for r in rows {
            let lat = r.get::<Option<i64>, _>("measured_latency_ms");
            list.push(json!({
                "id": r.get::<String, _>("provider_id"),
                "quota_id": r.get::<String, _>("quota_id"),
                "rate_id": r.get::<String, _>("rate_id"),
                "failure_domain": r.get::<String, _>("failure_domain"),
                "capability_status": r.get::<String, _>("capability_status"),
                "last_latency_ms": lat,
                "rate_limit_events": r.get::<i64, _>("rate_limit_events"),
            }));
        }
        Ok(list)
    }

    pub async fn get_quotas(&self) -> Result<Vec<Value>> {
        let rows = sqlx::query("SELECT quota_id, period_id, unit_label, hard_cap_micro_units, spent_micro_units FROM quota_accounts")
            .fetch_all(&self.pool)
            .await?;
        let mut list = Vec::new();
        for r in rows {
            let q_id: String = r.get("quota_id");
            let p_id: String = r.get("period_id");
            let cap = r.get::<i64, _>("hard_cap_micro_units");
            let base_spent = r.get::<i64, _>("spent_micro_units");

            let reserved: i64 = sqlx::query_scalar("SELECT COALESCE(SUM(cost_micro_units), 0) FROM rpc_attempts WHERE quota_id=? AND period_id=? AND status='RESERVED'")
                .bind(&q_id).bind(&p_id).fetch_one(&self.pool).await.unwrap_or(0);
            let ok_spent: i64 = sqlx::query_scalar("SELECT COALESCE(SUM(cost_micro_units), 0) FROM rpc_attempts WHERE quota_id=? AND period_id=? AND status='OK'")
                .bind(&q_id).bind(&p_id).fetch_one(&self.pool).await.unwrap_or(0);
            let uncertain: i64 = sqlx::query_scalar("SELECT COALESCE(SUM(cost_micro_units), 0) FROM rpc_attempts WHERE quota_id=? AND period_id=? AND status='CHARGED_UNKNOWN'")
                .bind(&q_id).bind(&p_id).fetch_one(&self.pool).await.unwrap_or(0);

            // quota_accounts.spent_micro_units is the conservative total reserved/charged ledger.
            // RESERVED, OK, CHARGED_UNKNOWN are mutually exclusive breakdowns only.
            let total_used = base_spent;
            let fraction = if cap > 0 {
                total_used as f64 / cap as f64
            } else {
                0.0
            };
            list.push(json!({
                "account": q_id,
                "period": p_id,
                "unit": r.get::<String, _>("unit_label"),
                "cap": cap.to_string(),
                "used": total_used.to_string(),
                "spent": ok_spent.to_string(),
                "reserved": reserved.to_string(),
                "uncertain": uncertain.to_string(),
                "fraction": fraction,
                "status": if total_used >= cap { "EXHAUSTED" } else { "OK" },
            }));
        }
        Ok(list)
    }

    pub async fn get_episodes_scoped(
        &self,
        run_id: Option<&str>,
        limit: i64,
        offset: i64,
    ) -> Result<Vec<Value>> {
        let effective_run: Option<String> = match run_id {
            Some(r) => Some(r.to_string()),
            None => {
                if let Some(m) = self.mode() {
                    sqlx::query_scalar("SELECT run_id FROM runs WHERE data_kind=? ORDER BY started_at_ms DESC, rowid DESC LIMIT 1")
                        .bind(m)
                        .fetch_optional(&self.pool)
                        .await?
                } else {
                    sqlx::query_scalar(
                        "SELECT run_id FROM runs ORDER BY started_at_ms DESC, rowid DESC LIMIT 1",
                    )
                    .fetch_optional(&self.pool)
                    .await?
                }
            }
        };

        let Some(r_id) = effective_run else {
            return Ok(Vec::new());
        };

        let rows = sqlx::query("SELECT episode_id, run_id, route_hash, base_token_address, amount_in_raw, evidence_grade, amount_out_raw, reason FROM episodes WHERE run_id=? ORDER BY rowid DESC, episode_id DESC LIMIT ? OFFSET ?")
            .bind(&r_id)
            .bind(limit)
            .bind(offset)
            .fetch_all(&self.pool)
            .await?;
        let mut list = Vec::new();
        for r in rows {
            list.push(json!({
                "episode_id": r.get::<String, _>("episode_id"),
                "run_id": r.get::<String, _>("run_id"),
                "route_hash": r.get::<String, _>("route_hash"),
                "base_token_address": r.get::<String, _>("base_token_address"),
                "amount_in_raw": r.get::<String, _>("amount_in_raw"),
                "evidence_grade": r.get::<String, _>("evidence_grade"),
                "amount_out_raw": r.get::<Option<String>, _>("amount_out_raw"),
                "reason": r.get::<Option<String>, _>("reason"),
            }));
        }
        Ok(list)
    }

    pub async fn get_episodes(&self, limit: i64, offset: i64) -> Result<Vec<Value>> {
        self.get_episodes_scoped(None, limit, offset).await
    }

    pub async fn get_curves(
        &self,
        episode_id: &str,
        view: Option<&str>,
        limit: Option<i64>,
        offset: Option<i64>,
    ) -> Result<Vec<Value>> {
        let lim = limit.unwrap_or(50).clamp(1, 100);
        let off = offset.unwrap_or(0).max(0);

        let ep_row = sqlx::query("SELECT run_id, route_hash, base_token_address, evidence_grade FROM episodes WHERE episode_id=?")
            .bind(episode_id)
            .fetch_optional(&self.pool)
            .await?;

        let evidence_grade = ep_row
            .as_ref()
            .map(|r| r.get::<String, _>("evidence_grade"));

        let rows = if let Some(v) = view {
            sqlx::query("SELECT cp.episode_id, cp.view, cp.horizon_ms, cp.status, cp.reason, cp.profit_lower_raw, cp.profit_upper_raw, cp.selected_anchor_id, cp.target_time_ms, cp.actual_state_time_ms, cp.knowledge_ready_at_ms, cp.boot_id, cp.source_resolution, a.block_hash, a.received_at_ms, a.knowledge_ready_at_ms AS anchor_ready_ms, a.source_agreement FROM curve_points cp LEFT JOIN state_anchors a ON cp.selected_anchor_id = a.anchor_id WHERE cp.episode_id=? AND cp.view=? ORDER BY cp.horizon_ms ASC LIMIT ? OFFSET ?")
                .bind(episode_id)
                .bind(v)
                .bind(lim)
                .bind(off)
                .fetch_all(&self.pool)
                .await?
        } else {
            sqlx::query("SELECT cp.episode_id, cp.view, cp.horizon_ms, cp.status, cp.reason, cp.profit_lower_raw, cp.profit_upper_raw, cp.selected_anchor_id, cp.target_time_ms, cp.actual_state_time_ms, cp.knowledge_ready_at_ms, cp.boot_id, cp.source_resolution, a.block_hash, a.received_at_ms, a.knowledge_ready_at_ms AS anchor_ready_ms, a.source_agreement FROM curve_points cp LEFT JOIN state_anchors a ON cp.selected_anchor_id = a.anchor_id WHERE cp.episode_id=? ORDER BY cp.view ASC, cp.horizon_ms ASC LIMIT ? OFFSET ?")
                .bind(episode_id)
                .bind(lim)
                .bind(off)
                .fetch_all(&self.pool)
                .await?
        };

        let mut list = Vec::new();
        for r in rows {
            let original_status: String = r.get("status");
            let original_reason: Option<String> = r.get("reason");
            let anchor_hash: Option<String> = r.get("block_hash");
            let recv_opt: Option<i64> = r.get("received_at_ms");
            let anchor_ready_opt: Option<i64> = r.get("anchor_ready_ms");
            let pt_target_opt: Option<i64> = r.get("target_time_ms");
            let pt_actual_state_opt: Option<i64> = r.get("actual_state_time_ms");
            let pt_ready_opt: Option<i64> = r.get("knowledge_ready_at_ms");
            let pt_boot_id: Option<String> = r.get("boot_id");
            let pt_source_res: Option<String> = r.get("source_resolution");
            let anchor_agreement: Option<String> = r.get("source_agreement");

            let has_anchor = anchor_hash.is_some();
            let (status, reason) = if !has_anchor && original_status == "OK" {
                (
                    "UNKNOWN".to_string(),
                    Some(
                        original_reason
                            .unwrap_or_else(|| "MISSING_STATE_ANCHOR_BINDING".to_string()),
                    ),
                )
            } else {
                (original_status, original_reason)
            };

            let actual_state_time_ms = pt_actual_state_opt.map(|t| t as u64);
            let state_time_ms = actual_state_time_ms.or(recv_opt.map(|t| t as u64));

            let ready_ms = pt_ready_opt.or(anchor_ready_opt).map(|t| t as u64);
            let uncertainty = match (ready_ms, state_time_ms) {
                (Some(ready), Some(st)) => Some(ready.saturating_sub(st)),
                _ => None,
            };

            let source_res = pt_source_res.or(anchor_agreement);

            list.push(json!({
                "episode_id": r.get::<String, _>("episode_id"),
                "view": r.get::<String, _>("view"),
                "horizon_ms": r.get::<i64, _>("horizon_ms"),
                "status": status,
                "reason": reason,
                "profit_lower_raw": r.get::<Option<String>, _>("profit_lower_raw"),
                "profit_upper_raw": r.get::<Option<String>, _>("profit_upper_raw"),
                "anchor_hash": anchor_hash,
                "state_time_ms": state_time_ms,
                "actual_state_time_ms": actual_state_time_ms,
                "target_time_ms": pt_target_opt.map(|t| t as u64),
                "knowledge_ready_ms": ready_ms,
                "timing_uncertainty_ms": uncertainty,
                "source_resolution": source_res,
                "evidence_grade": evidence_grade.clone(),
                "boot_id": pt_boot_id,
            }));
        }
        Ok(list)
    }

    pub async fn get_capital_summary(
        &self,
        run_id: Option<&str>,
        base_token: Option<&str>,
        capital_raw: Option<u128>,
    ) -> Result<Value> {
        let Some(r_id) = run_id else {
            return Ok(json!({
                "status": "UNKNOWN",
                "reason": "RUN_SCOPE_REQUIRED",
                "live_pnl": null,
                "turnover_total": null,
                "turnover_per_day": null,
                "idle_fraction": null,
            }));
        };

        let run_opt =
            sqlx::query("SELECT data_kind, started_at_ms, stop_at_ms FROM runs WHERE run_id = ?")
                .bind(r_id)
                .fetch_optional(&self.pool)
                .await?;

        let (data_kind, started_at_ms, stop_at_ms) = match run_opt {
            Some(r) => (
                r.get::<String, _>("data_kind"),
                r.get::<Option<i64>, _>("started_at_ms"),
                r.get::<Option<i64>, _>("stop_at_ms"),
            ),
            None => {
                return Ok(json!({
                    "status": "UNKNOWN",
                    "reason": "RUN_NOT_FOUND",
                    "live_pnl": null,
                    "turnover_total": null,
                    "turnover_per_day": null,
                    "idle_fraction": null,
                }));
            }
        };

        let start_ms = started_at_ms.unwrap_or(0) as u64;
        let end_ms = stop_at_ms.map(|t| t as u64).unwrap_or_else(crate::wall_ms);
        let obs_window_ms = end_ms.saturating_sub(start_ms).max(1);

        let tok = base_token.unwrap_or("USDC");

        // Query persisted capital scenarios for (run_id, base_token)
        let sc_rows = sqlx::query(
            "SELECT scenario_id, run_id, base_token_address, initial_capital_raw, lock_model,
                    turnover_total, turnover_per_day, capital_utilization_amount_time,
                    time_idle_no_position_ms, scheduled_count, completed_count, unfinished_count,
                    right_censored_count, unfinished_amount_raw, completed_input_raw,
                    conflict_count, observed_ms, status
             FROM capital_scenarios
             WHERE run_id = ? AND base_token_address = ?
             ORDER BY CAST(initial_capital_raw AS INTEGER) ASC",
        )
        .bind(r_id)
        .bind(tok)
        .fetch_all(&self.pool)
        .await?;

        let mut scenarios_json = Vec::new();
        let mut matched_scenario: Option<Value> = None;

        for r in sc_rows {
            let sc_id: String = r.get("scenario_id");
            let init_cap_raw: String = r.get("initial_capital_raw");
            let turn_tot: Option<f64> = r.get("turnover_total");
            let turn_day: Option<f64> = r.get("turnover_per_day");
            let util: Option<f64> = r.get("capital_utilization_amount_time");
            let idle_ms: Option<i64> = r.get("time_idle_no_position_ms");
            let sched_cnt: i64 = r.get("scheduled_count");
            let comp_cnt: i64 = r.get("completed_count");
            let unfin_cnt: i64 = r.get("unfinished_count");
            let rc_cnt: i64 = r.get("right_censored_count");
            let unfin_amt: Option<String> = r.get("unfinished_amount_raw");
            let comp_amt: Option<String> = r.get("completed_input_raw");
            let conf_cnt: i64 = r.get("conflict_count");
            let obs_ms: i64 = r.get("observed_ms");
            let sc_status: String = r.get("status");

            let sc_val = json!({
                "scenario_id": sc_id,
                "run_id": r_id,
                "base_token_address": tok,
                "initial_capital_raw": init_cap_raw,
                "lock_model": r.get::<String, _>("lock_model"),
                "turnover_total": turn_tot,
                "turnover_per_day": turn_day,
                "capital_utilization_amount_time": util,
                "time_idle_no_position_ms": idle_ms.map(|t| t as u64),
                "scheduled_count": sched_cnt as u64,
                "completed_count": comp_cnt as u64,
                "unfinished_count": unfin_cnt as u64,
                "right_censored_count": rc_cnt as u64,
                "unfinished_amount_raw": unfin_amt,
                "completed_input_raw": comp_amt,
                "conflict_count": conf_cnt as u64,
                "observed_ms": obs_ms as u64,
                "status": sc_status,
            });

            if let Some(c) = capital_raw {
                if init_cap_raw == c.to_string() {
                    matched_scenario = Some(sc_val.clone());
                }
            }

            scenarios_json.push(sc_val);
        }

        // If capital_raw is supplied, it may ONLY select an exactly persisted scenario
        if capital_raw.is_some() {
            if let Some(sc) = matched_scenario {
                let init_cap = sc["initial_capital_raw"].as_str().unwrap_or("0");
                let turn_tot = sc["turnover_total"].as_f64();
                let turn_day = sc["turnover_per_day"].as_f64();
                let util = sc["capital_utilization_amount_time"].as_f64();
                let idle_ms = sc["time_idle_no_position_ms"].as_u64();
                let unfin_cnt = sc["unfinished_count"].as_u64().unwrap_or(0);
                let status_str = sc["status"].as_str().unwrap_or("VALID");

                return Ok(json!({
                    "run_id": r_id,
                    "data_kind": data_kind,
                    "base_token": tok,
                    "configured_capital": init_cap,
                    "turnover_total": turn_tot,
                    "turnover_per_day": turn_day,
                    "capital_utilization_amount_time": util,
                    "time_idle_no_position_ms": idle_ms,
                    "unfinished_count": unfin_cnt,
                    "events_count": sc["scheduled_count"],
                    "total_observed_ms": sc["observed_ms"],
                    "live_pnl": null,
                    "status": status_str,
                    "scenarios": scenarios_json,
                }));
            } else {
                // Arbitrary values must return SCENARIO_NOT_FOUND; never recompute old events
                return Ok(json!({
                    "run_id": r_id,
                    "data_kind": data_kind,
                    "base_token": tok,
                    "status": "UNKNOWN",
                    "reason": "SCENARIO_NOT_FOUND",
                    "live_pnl": null,
                    "turnover_total": null,
                    "turnover_per_day": null,
                    "capital_utilization_amount_time": null,
                    "time_idle_no_position_ms": null,
                    "unfinished_count": 0,
                    "scenarios": scenarios_json,
                }));
            }
        }

        // When capital_raw is NOT supplied: return full scenarios array
        if !scenarios_json.is_empty() {
            let rep = scenarios_json
                .iter()
                .find(|s| s["initial_capital_raw"] == "500000000")
                .or_else(|| scenarios_json.first())
                .unwrap();

            let init_cap = rep["initial_capital_raw"].as_str().unwrap_or("0");
            let turn_tot = rep["turnover_total"].as_f64();
            let turn_day = rep["turnover_per_day"].as_f64();
            let util = rep["capital_utilization_amount_time"].as_f64();
            let idle_ms = rep["time_idle_no_position_ms"].as_u64();
            let unfin_cnt = rep["unfinished_count"].as_u64().unwrap_or(0);
            let status_str = rep["status"].as_str().unwrap_or("VALID");

            Ok(json!({
                "run_id": r_id,
                "data_kind": data_kind,
                "base_token": tok,
                "configured_capital": init_cap,
                "turnover_total": turn_tot,
                "turnover_per_day": turn_day,
                "capital_utilization_amount_time": util,
                "time_idle_no_position_ms": idle_ms,
                "unfinished_count": unfin_cnt,
                "events_count": rep["scheduled_count"],
                "total_observed_ms": rep["observed_ms"],
                "live_pnl": null,
                "status": status_str,
                "scenarios": scenarios_json,
            }))
        } else {
            Ok(json!({
                "run_id": r_id,
                "data_kind": data_kind,
                "base_token": tok,
                "configured_capital": "0",
                "turnover_total": null,
                "turnover_per_day": null,
                "capital_utilization_amount_time": null,
                "time_idle_no_position_ms": null,
                "unfinished_count": 0,
                "events_count": 0,
                "total_observed_ms": obs_window_ms,
                "live_pnl": null,
                "status": "NOT_EVALUATED",
                "scenarios": [],
            }))
        }
    }

    pub async fn episode_belongs_to_run(&self, episode_id: &str, run_id: &str) -> Result<bool> {
        let count: i64 =
            sqlx::query_scalar("SELECT count(*) FROM episodes WHERE episode_id=? AND run_id=?")
                .bind(episode_id)
                .bind(run_id)
                .fetch_one(&self.pool)
                .await?;
        Ok(count > 0)
    }
}

pub fn sqlite_wal_fixed(version: &str) -> bool {
    let parts: Vec<u32> = version.split('.').filter_map(|v| v.parse().ok()).collect();
    if parts.len() != 3 {
        return false;
    }
    let v = (parts[0], parts[1], parts[2]);
    // Required WAL version gate: (3,51,3)
    v >= (3, 51, 3) || v == (3, 44, 6) || v == (3, 50, 7)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    async fn test_get_episodes_newest_first_deterministic() {
        let dir = tempfile::tempdir().expect("tempdir");
        let db_path = dir.path().join("test_store.db");
        let store = Store::open(db_path.to_str().unwrap(), false)
            .await
            .expect("open store");

        // Insert run record for foreign key reference
        store
            .record_run("run-1", "OBSERVATION", "RUNNING", 1000, "hash-1")
            .await
            .expect("record run");

        // Insert 3 episodes sequentially: ep-1, ep-2, ep-3
        store
            .save_episode("ep-1", "run-1", "route-1", "0xbase", "100", "Q", None, None)
            .await
            .expect("save ep-1");
        store
            .save_episode("ep-2", "run-1", "route-2", "0xbase", "200", "Q", None, None)
            .await
            .expect("save ep-2");
        store
            .save_episode("ep-3", "run-1", "route-3", "0xbase", "300", "Q", None, None)
            .await
            .expect("save ep-3");

        // Query with limit 10, offset 0 -> must return newest first: ep-3, ep-2, ep-1
        let episodes = store.get_episodes(10, 0).await.expect("get_episodes");
        assert_eq!(episodes.len(), 3);
        assert_eq!(episodes[0]["episode_id"], "ep-3");
        assert_eq!(episodes[1]["episode_id"], "ep-2");
        assert_eq!(episodes[2]["episode_id"], "ep-1");

        // Verify pagination stability with offset
        let page1 = store.get_episodes(2, 0).await.expect("page 1");
        assert_eq!(page1.len(), 2);
        assert_eq!(page1[0]["episode_id"], "ep-3");
        assert_eq!(page1[1]["episode_id"], "ep-2");

        let page2 = store.get_episodes(2, 2).await.expect("page 2");
        assert_eq!(page2.len(), 1);
        assert_eq!(page2[0]["episode_id"], "ep-1");
    }
}
