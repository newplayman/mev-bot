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
}

impl Store {
    pub async fn open(path: &str, formal: bool) -> Result<Self> {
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

        // Crash recovery: recover uncompleted in-flight attempts to CHARGED_UNKNOWN
        sqlx::query("UPDATE rpc_attempts SET status='CHARGED_UNKNOWN', error_code='CRASH_RECOVERY' WHERE status='RESERVED'")
            .execute(&pool)
            .await?;

        Ok(Self { pool })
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
        let raw = serde_json::to_string(payload)?;
        sqlx::query("INSERT INTO dashboard_snapshots(id,payload_json) VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload_json=excluded.payload_json")
            .bind(raw).execute(&self.pool).await?;
        Ok(())
    }

    pub async fn dashboard(&self) -> Result<Value> {
        let raw: Option<String> =
            sqlx::query_scalar("SELECT payload_json FROM dashboard_snapshots WHERE id=1")
                .fetch_optional(&self.pool)
                .await?;
        match raw {
            Some(s) => Ok(serde_json::from_str(&s)?),
            None => Ok(serde_json::json!({
                "data_kind":"NOT_RUN","status":"NO_OBSERVATION","live_pnl":null,
                "providers":[],"quotas":[],"curves":[],"coverage":null,
                "message":"No market data has been collected."
            })),
        }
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
    ) -> Result<()> {
        let h_i64 = i64::try_from(horizon_ms).unwrap_or(0);
        sqlx::query("INSERT INTO curve_points(episode_id,view,horizon_ms,status,reason,profit_lower_raw,profit_upper_raw) VALUES(?,?,?,?,?,?,?) ON CONFLICT(episode_id,view,horizon_ms) DO UPDATE SET status=excluded.status,reason=excluded.reason,profit_lower_raw=excluded.profit_lower_raw,profit_upper_raw=excluded.profit_upper_raw")
            .bind(episode_id)
            .bind(view)
            .bind(h_i64)
            .bind(status)
            .bind(reason)
            .bind(profit_lower_raw)
            .bind(profit_upper_raw)
            .execute(&self.pool)
            .await?;
        Ok(())
    }

    pub async fn save_capital_event(
        &self,
        event_id: &str,
        run_id: &str,
        episode_id: &str,
        amount_in_raw: &str,
        selected_at_ms: u64,
        release_at_ms: u64,
    ) -> Result<()> {
        let sel = i64::try_from(selected_at_ms).unwrap_or(0);
        let rel = i64::try_from(release_at_ms).unwrap_or(1);
        sqlx::query("INSERT INTO capital_events(event_id,run_id,episode_id,amount_in_raw,selected_at_ms,release_at_ms,scenario_only) VALUES(?,?,?,?,?,?,1) ON CONFLICT(event_id) DO NOTHING")
            .bind(event_id)
            .bind(run_id)
            .bind(episode_id)
            .bind(amount_in_raw)
            .bind(sel)
            .bind(rel)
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
        sqlx::query("INSERT INTO evidence_files(evidence_id,relative_path,sha256,bytes,kind) VALUES(?,?,?,?,?) ON CONFLICT(evidence_id) DO NOTHING")
            .bind(evidence_id)
            .bind(relative_path)
            .bind(sha256)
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
            list.push(json!({
                "id": r.get::<String, _>("provider_id"),
                "quota_id": r.get::<String, _>("quota_id"),
                "rate_id": r.get::<String, _>("rate_id"),
                "failure_domain": r.get::<String, _>("failure_domain"),
                "capability_status": r.get::<String, _>("capability_status"),
                "p95_ms": r.get::<Option<i64>, _>("measured_latency_ms"),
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

            let spent_actual = base_spent.max(ok_spent);
            let total_used = spent_actual
                .saturating_add(reserved)
                .saturating_add(uncertain);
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
                "spent": spent_actual.to_string(),
                "reserved": reserved.to_string(),
                "uncertain": uncertain.to_string(),
                "fraction": fraction,
                "status": if total_used >= cap { "EXHAUSTED" } else { "OK" },
            }));
        }
        Ok(list)
    }

    pub async fn get_episodes(&self, limit: i64, offset: i64) -> Result<Vec<Value>> {
        let rows = sqlx::query("SELECT episode_id, run_id, route_hash, base_token_address, amount_in_raw, evidence_grade, amount_out_raw, reason FROM episodes ORDER BY rowid DESC, episode_id DESC LIMIT ? OFFSET ?")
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

        let anchor_row = sqlx::query("SELECT block_hash, received_at_ms, knowledge_ready_at_ms, source_agreement FROM state_anchors ORDER BY received_at_ms DESC LIMIT 1")
            .fetch_optional(&self.pool)
            .await?;

        let (anchor_hash, state_time_ms, knowledge_ready_ms, timing_uncertainty_ms, source_res) =
            match anchor_row {
                Some(ref a) => {
                    let recv: i64 = a.get("received_at_ms");
                    let ready: i64 = a.get("knowledge_ready_at_ms");
                    (
                        Some(a.get::<String, _>("block_hash")),
                        Some(recv as u64),
                        Some(ready as u64),
                        Some(ready.saturating_sub(recv) as u64),
                        Some(a.get::<String, _>("source_agreement")),
                    )
                }
                None => (None, None, None, None, None),
            };

        let evidence_grade = ep_row
            .as_ref()
            .map(|r| r.get::<String, _>("evidence_grade"));

        let rows = if let Some(v) = view {
            sqlx::query("SELECT episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw FROM curve_points WHERE episode_id=? AND view=? ORDER BY horizon_ms ASC LIMIT ? OFFSET ?")
                .bind(episode_id)
                .bind(v)
                .bind(lim)
                .bind(off)
                .fetch_all(&self.pool)
                .await?
        } else {
            sqlx::query("SELECT episode_id, view, horizon_ms, status, reason, profit_lower_raw, profit_upper_raw FROM curve_points WHERE episode_id=? ORDER BY view ASC, horizon_ms ASC LIMIT ? OFFSET ?")
                .bind(episode_id)
                .bind(lim)
                .bind(off)
                .fetch_all(&self.pool)
                .await?
        };
        let mut list = Vec::new();
        for r in rows {
            list.push(json!({
                "episode_id": r.get::<String, _>("episode_id"),
                "view": r.get::<String, _>("view"),
                "horizon_ms": r.get::<i64, _>("horizon_ms"),
                "status": r.get::<String, _>("status"),
                "reason": r.get::<Option<String>, _>("reason"),
                "profit_lower_raw": r.get::<Option<String>, _>("profit_lower_raw"),
                "profit_upper_raw": r.get::<Option<String>, _>("profit_upper_raw"),
                "anchor_hash": anchor_hash.clone(),
                "state_time_ms": state_time_ms,
                "knowledge_ready_ms": knowledge_ready_ms,
                "timing_uncertainty_ms": timing_uncertainty_ms,
                "source_resolution": source_res.clone(),
                "evidence_grade": evidence_grade.clone(),
            }));
        }
        Ok(list)
    }

    pub async fn get_capital_summary(&self) -> Result<Value> {
        let events = sqlx::query("SELECT amount_in_raw, selected_at_ms, release_at_ms FROM capital_events ORDER BY selected_at_ms ASC")
            .fetch_all(&self.pool)
            .await?;

        if events.is_empty() {
            return Ok(json!({
                "base_token": "USDC",
                "example_capital": "500",
                "time_to_flat_ms": null,
                "scheduled_turnover": null,
                "idle_fraction": null,
                "events_count": 0,
                "live_pnl": null,
                "status": "NOT_EVALUATED",
            }));
        }

        let mut total_input: u128 = 0;
        let mut total_locked_ms: u64 = 0;
        let mut min_selected: i64 = i64::MAX;
        let mut max_release: i64 = i64::MIN;
        let mut last_selected: i64 = 0;
        let mut last_release: i64 = 0;

        for e in &events {
            let amt_str: String = e.get("amount_in_raw");
            let amt: u128 = amt_str.parse().unwrap_or(0);
            total_input = total_input.saturating_add(amt);

            let sel: i64 = e.get("selected_at_ms");
            let rel: i64 = e.get("release_at_ms");
            let lock_dur = (rel.saturating_sub(sel)) as u64;
            total_locked_ms = total_locked_ms.saturating_add(lock_dur);

            min_selected = min_selected.min(sel);
            max_release = max_release.max(rel);
            last_selected = sel;
            last_release = rel;
        }

        let example_cap_u128: u128 = 500_000_000; // 500 USDC
        let turnover = (total_input as f64) / (example_cap_u128 as f64);
        let total_span_ms = (max_release.saturating_sub(min_selected)).max(1) as u64;
        let idle = 1.0 - ((total_locked_ms.min(total_span_ms) as f64) / (total_span_ms as f64));
        let time_to_flat = (last_release.saturating_sub(last_selected)) as u64;

        Ok(json!({
            "base_token": "USDC",
            "example_capital": "500",
            "time_to_flat_ms": time_to_flat,
            "scheduled_turnover": turnover,
            "idle_fraction": idle.max(0.0),
            "events_count": events.len(),
            "live_pnl": null,
            "status": "EVALUATED_SCENARIO_ONLY",
        }))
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
