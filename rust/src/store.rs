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

    #[allow(clippy::too_many_arguments)]
    pub async fn save_opportunity_window(
        &self,
        window_id: &str,
        run_id: &str,
        route_hash: &str,
        start_block: u64,
        end_block: u64,
        first_observed_ms: u64,
        last_observed_ms: u64,
    ) -> Result<bool> {
        let start_b = i64::try_from(start_block).unwrap_or(0);
        let end_b = i64::try_from(end_block).unwrap_or(0);
        let first_ms = i64::try_from(first_observed_ms).unwrap_or(0);
        let last_ms = i64::try_from(last_observed_ms).unwrap_or(0);

        let res = sqlx::query(
            "INSERT INTO opportunity_windows(window_id,run_id,route_hash,start_block,end_block,first_seen_at_ms,last_seen_at_ms,sample_count) VALUES(?,?,?,?,?,?,?,1) ON CONFLICT(run_id,route_hash) DO UPDATE SET start_block = MIN(opportunity_windows.start_block, excluded.start_block), end_block = MAX(opportunity_windows.end_block, excluded.end_block), last_seen_at_ms = MAX(opportunity_windows.last_seen_at_ms, excluded.last_seen_at_ms), sample_count = opportunity_windows.sample_count + 1",
        )
        .bind(window_id)
        .bind(run_id)
        .bind(route_hash)
        .bind(start_b)
        .bind(end_b)
        .bind(first_ms)
        .bind(last_ms)
        .execute(&self.pool)
        .await?;
        Ok(res.rows_affected() > 0)
    }

    #[allow(clippy::too_many_arguments)]
    pub async fn save_quote_sample(
        &self,
        sample_id: &str,
        window_id: &str,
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
        let block_i64 = i64::try_from(block_number).unwrap_or(0);
        let cost_i64 = cost_micro_units.map(|c| i64::try_from(c).unwrap_or(0));
        let state_time_i64 = state_time_ms.map(|t| i64::try_from(t).unwrap_or(0));
        let created_i64 = i64::try_from(created_at_ms).unwrap_or(0);

        let res = sqlx::query(
            "INSERT OR REPLACE INTO opportunity_quote_samples(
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
        .await?;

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
        let hash_prefix = if anchor.block_hash.len() >= 10 {
            &anchor.block_hash[..10]
        } else {
            &anchor.block_hash
        };
        let anchor_id = format!(
            "{}:{}:{}",
            anchor.chain_id, anchor.block_number, hash_prefix
        );
        let chain_id = i64::try_from(anchor.chain_id).unwrap_or(4663);
        let block_num = i64::try_from(anchor.block_number).unwrap_or(0);
        let recv = i64::try_from(received_at_ms).unwrap_or(0);
        let ready = i64::try_from(knowledge_ready_at_ms).unwrap_or(0);
        let complete = if anchor.complete_prefix { 1 } else { 0 };
        sqlx::query("INSERT INTO state_anchors(anchor_id,chain_id,block_number,block_hash,source_agreement,complete_prefix,received_at_ms,knowledge_ready_at_ms) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING")
            .bind(anchor_id)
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
        sqlx::query("INSERT INTO episodes(episode_id,run_id,route_hash,base_token_address,amount_in_raw,evidence_grade,amount_out_raw,reason) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(episode_id) DO UPDATE SET amount_out_raw=excluded.amount_out_raw,reason=excluded.reason")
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
        knowledge_ready_at_ms: Option<u64>,
        boot_id: Option<&str>,
        source_resolution: Option<&str>,
    ) -> Result<()> {
        if status == "OK" && selected_anchor_id.is_none() {
            return Err(AtsError::Unsupported("MISSING_STATE_ANCHOR_BINDING"));
        }
        let h_i64 = i64::try_from(horizon_ms).unwrap_or(0);
        let target_i64 = target_time_ms.map(|t| i64::try_from(t).unwrap_or(0));
        let ready_i64 = knowledge_ready_at_ms.map(|t| i64::try_from(t).unwrap_or(0));
        sqlx::query("INSERT INTO curve_points(episode_id,view,horizon_ms,status,reason,profit_lower_raw,profit_upper_raw,selected_anchor_id,target_time_ms,knowledge_ready_at_ms,boot_id,source_resolution) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(episode_id,view,horizon_ms) DO UPDATE SET status=excluded.status,reason=excluded.reason,profit_lower_raw=excluded.profit_lower_raw,profit_upper_raw=excluded.profit_upper_raw,selected_anchor_id=excluded.selected_anchor_id,target_time_ms=excluded.target_time_ms,knowledge_ready_at_ms=excluded.knowledge_ready_at_ms,boot_id=excluded.boot_id,source_resolution=excluded.source_resolution")
            .bind(episode_id)
            .bind(view)
            .bind(h_i64)
            .bind(status)
            .bind(reason)
            .bind(profit_lower_raw)
            .bind(profit_upper_raw)
            .bind(selected_anchor_id)
            .bind(target_i64)
            .bind(ready_i64)
            .bind(boot_id)
            .bind(source_resolution)
            .execute(&self.pool)
            .await?;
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
        base_token_address: Option<&str>,
    ) -> Result<()> {
        let sel = i64::try_from(selected_at_ms).unwrap_or(0);
        let rel = i64::try_from(release_at_ms).unwrap_or(1);
        let base_tok = base_token_address.unwrap_or("USDC");
        sqlx::query("INSERT INTO capital_events(event_id,run_id,episode_id,amount_in_raw,selected_at_ms,release_at_ms,scenario_only,base_token_address) VALUES(?,?,?,?,?,?,1,?) ON CONFLICT(event_id) DO NOTHING")
            .bind(event_id)
            .bind(run_id)
            .bind(episode_id)
            .bind(amount_in_raw)
            .bind(sel)
            .bind(rel)
            .bind(base_tok)
            .execute(&self.pool)
            .await?;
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
        sqlx::query("INSERT INTO evidence_files(evidence_id,relative_path,sha256,bytes,kind) VALUES(?,?,?,?,?) ON CONFLICT(evidence_id) DO NOTHING")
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
            sqlx::query("SELECT cp.episode_id, cp.view, cp.horizon_ms, cp.status, cp.reason, cp.profit_lower_raw, cp.profit_upper_raw, cp.selected_anchor_id, cp.target_time_ms, cp.knowledge_ready_at_ms, cp.boot_id, cp.source_resolution, a.block_hash, a.received_at_ms, a.knowledge_ready_at_ms AS anchor_ready_ms, a.source_agreement FROM curve_points cp LEFT JOIN state_anchors a ON cp.selected_anchor_id = a.anchor_id WHERE cp.episode_id=? AND cp.view=? ORDER BY cp.horizon_ms ASC LIMIT ? OFFSET ?")
                .bind(episode_id)
                .bind(v)
                .bind(lim)
                .bind(off)
                .fetch_all(&self.pool)
                .await?
        } else {
            sqlx::query("SELECT cp.episode_id, cp.view, cp.horizon_ms, cp.status, cp.reason, cp.profit_lower_raw, cp.profit_upper_raw, cp.selected_anchor_id, cp.target_time_ms, cp.knowledge_ready_at_ms, cp.boot_id, cp.source_resolution, a.block_hash, a.received_at_ms, a.knowledge_ready_at_ms AS anchor_ready_ms, a.source_agreement FROM curve_points cp LEFT JOIN state_anchors a ON cp.selected_anchor_id = a.anchor_id WHERE cp.episode_id=? ORDER BY cp.view ASC, cp.horizon_ms ASC LIMIT ? OFFSET ?")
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
            let pt_ready_opt: Option<i64> = r.get("knowledge_ready_at_ms");
            let pt_boot_id: Option<String> = r.get("boot_id");
            let pt_source_res: Option<String> = r.get("source_resolution");
            let anchor_agreement: Option<String> = r.get("source_agreement");

            let has_anchor = anchor_hash.is_some();
            let (status, reason) = if !has_anchor {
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

            let state_time_ms = if has_anchor {
                pt_target_opt.or(recv_opt).map(|t| t as u64)
            } else {
                None
            };

            let ready_ms = pt_ready_opt.or(anchor_ready_opt).map(|t| t as u64);
            let uncertainty = match (ready_ms, recv_opt) {
                (Some(ready), Some(recv)) => Some(ready.saturating_sub(recv as u64)),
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
                "knowledge_ready_ms": ready_ms,
                "timing_uncertainty_ms": uncertainty,
                "source_resolution": source_res,
                "evidence_grade": evidence_grade.clone(),
                "target_time_ms": pt_target_opt.map(|t| t as u64),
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
                "scheduled_turnover": null,
                "idle_fraction": null,
            }));
        };

        let cap_val = match capital_raw {
            Some(c) if c > 0 => c,
            _ => {
                return Ok(json!({
                    "run_id": r_id,
                    "base_token": base_token.unwrap_or("USDC"),
                    "status": "UNKNOWN",
                    "reason": "CAPITAL_RAW_REQUIRED_POSITIVE",
                    "live_pnl": null,
                    "scheduled_turnover": null,
                    "idle_fraction": null,
                }));
            }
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
                    "scheduled_turnover": null,
                    "idle_fraction": null,
                }));
            }
        };

        let start_ms = started_at_ms.unwrap_or(0) as u64;
        let end_ms = stop_at_ms.map(|t| t as u64).unwrap_or_else(crate::wall_ms);
        let obs_window_ms = end_ms.saturating_sub(start_ms).max(1);

        let tok = base_token.unwrap_or("USDC");
        let events = sqlx::query(
            "SELECT amount_in_raw, selected_at_ms, release_at_ms FROM capital_events WHERE run_id = ? AND base_token_address = ? ORDER BY selected_at_ms ASC",
        )
        .bind(r_id)
        .bind(tok)
        .fetch_all(&self.pool)
        .await?;

        if events.is_empty() {
            return Ok(json!({
                "run_id": r_id,
                "data_kind": data_kind,
                "base_token": tok,
                "configured_capital": cap_val.to_string(),
                "time_to_flat_ms": null,
                "scheduled_turnover": null,
                "idle_fraction": null,
                "events_count": 0,
                "locked_duration_ms": 0,
                "total_observed_ms": obs_window_ms,
                "live_pnl": null,
                "status": "NOT_EVALUATED",
            }));
        }

        let mut total_input: u128 = 0;
        let mut intervals: Vec<(u64, u64)> = Vec::new();
        let mut last_selected: u64 = 0;
        let mut last_release: u64 = 0;

        for e in &events {
            let amt_str: String = e.get("amount_in_raw");
            let amt: u128 = amt_str.parse().unwrap_or(0);
            total_input = total_input.saturating_add(amt);

            let sel = e.get::<i64, _>("selected_at_ms") as u64;
            let rel = e.get::<i64, _>("release_at_ms") as u64;

            // Clamp lock interval to [start_ms, end_ms] before union
            let clamped_start = sel.max(start_ms);
            let clamped_end = rel.min(end_ms);
            if clamped_end > clamped_start {
                intervals.push((clamped_start, clamped_end));
            }
            last_selected = sel;
            last_release = rel;
        }

        let total_locked_union = crate::scheduler::compute_locked_duration_union(&intervals);
        let turnover = Some((total_input as f64) / (cap_val as f64));
        let idle = 1.0 - ((total_locked_union.min(obs_window_ms) as f64) / (obs_window_ms as f64));
        let time_to_flat = last_release.saturating_sub(last_selected);

        Ok(json!({
            "run_id": r_id,
            "data_kind": data_kind,
            "base_token": tok,
            "configured_capital": cap_val.to_string(),
            "time_to_flat_ms": time_to_flat,
            "scheduled_turnover": turnover,
            "idle_fraction": idle.max(0.0),
            "events_count": events.len(),
            "locked_duration_ms": total_locked_union,
            "total_observed_ms": obs_window_ms,
            "live_pnl": null,
            "status": "EVALUATED_SCENARIO_ONLY",
        }))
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
