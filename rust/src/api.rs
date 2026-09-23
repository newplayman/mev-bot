use crate::{AtsError, Result, store::Store};
use axum::{
    Json, Router,
    extract::{Path, Query, State},
    http::StatusCode,
    response::{Html, IntoResponse, Response},
    routing::get,
};
use serde::Deserialize;

#[derive(Deserialize)]
struct EpisodesQuery {
    run_id: Option<String>,
    limit: Option<i64>,
    offset: Option<i64>,
}

#[derive(Deserialize)]
struct CapitalQuery {
    run_id: Option<String>,
    base_token: Option<String>,
    capital_raw: Option<String>,
}
#[derive(Deserialize)]
struct CurvesQuery {
    episode_id: Option<String>,
    run_id: Option<String>,
    view: Option<String>,
    limit: Option<i64>,
    offset: Option<i64>,
}

async fn overview(State(store): State<Store>) -> impl IntoResponse {
    match store.dashboard().await {
        Ok(v) => (StatusCode::OK, Json(v)),
        Err(_) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"status":"STORAGE_FAILURE"})),
        ),
    }
}

async fn providers(State(store): State<Store>) -> impl IntoResponse {
    match store.get_providers().await {
        Ok(v) => (StatusCode::OK, Json(v)),
        Err(_) => (StatusCode::INTERNAL_SERVER_ERROR, Json(Vec::new())),
    }
}

async fn quotas(State(store): State<Store>) -> impl IntoResponse {
    match store.get_quotas().await {
        Ok(v) => (StatusCode::OK, Json(v)),
        Err(_) => (StatusCode::INTERNAL_SERVER_ERROR, Json(Vec::new())),
    }
}

async fn coverage(_state: State<Store>) -> impl IntoResponse {
    let list: Vec<serde_json::Value> = Vec::new();
    (StatusCode::OK, Json(list))
}

async fn episodes(
    State(store): State<Store>,
    Query(query): Query<EpisodesQuery>,
) -> impl IntoResponse {
    let limit = query.limit.unwrap_or(20).clamp(1, 100);
    let offset = query.offset.unwrap_or(0).max(0);

    match store
        .get_episodes_scoped(query.run_id.as_deref(), limit, offset)
        .await
    {
        Ok(v) => (StatusCode::OK, Json(serde_json::json!(v))),
        Err(_) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"error": "STORAGE_FAILURE"})),
        ),
    }
}

async fn curves(State(store): State<Store>, Query(query): Query<CurvesQuery>) -> impl IntoResponse {
    let ep = match query.episode_id {
        Some(ref id) if !id.trim().is_empty() => id.trim().to_string(),
        _ => {
            return (
                StatusCode::BAD_REQUEST,
                Json(serde_json::json!({"error": "EPISODE_ID_REQUIRED"})),
            );
        }
    };

    let run_scope = match query.run_id {
        Some(ref r) if !r.trim().is_empty() => Some(r.clone()),
        _ => match store.dashboard().await {
            Ok(dash) => dash
                .get("run_id")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            Err(_) => None,
        },
    };

    if let Some(r_id) = run_scope {
        match store.episode_belongs_to_run(&ep, &r_id).await {
            Ok(true) => {}
            Ok(false) => {
                return (
                    StatusCode::BAD_REQUEST,
                    Json(serde_json::json!({
                        "error": "EPISODE_NOT_IN_RUN",
                        "message": format!("Episode '{}' does not belong to run '{}'", ep, r_id)
                    })),
                );
            }
            Err(_) => {
                return (
                    StatusCode::INTERNAL_SERVER_ERROR,
                    Json(serde_json::json!({"error": "STORAGE_ERROR"})),
                );
            }
        }
    }

    let view = query.view.as_deref();
    match store.get_curves(&ep, view, query.limit, query.offset).await {
        Ok(v) => (StatusCode::OK, Json(serde_json::json!(v))),
        Err(_) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"error": "STORAGE_ERROR"})),
        ),
    }
}

async fn capital(State(store): State<Store>, Query(query): Query<CapitalQuery>) -> Response {
    let capital_raw_parsed = match query.capital_raw {
        None => None,
        Some(ref s) => {
            if s.is_empty()
                || !s.chars().all(|c| c.is_ascii_digit())
                || (s.len() > 1 && s.starts_with('0'))
            {
                return (
                    StatusCode::BAD_REQUEST,
                    Json(serde_json::json!({
                        "error": "INVALID_CAPITAL_RAW",
                        "message": "capital_raw must be an exact canonical decimal string"
                    })),
                )
                    .into_response();
            }
            match s.parse::<u128>() {
                Ok(val) => Some(val),
                Err(_) => {
                    return (
                        StatusCode::BAD_REQUEST,
                        Json(serde_json::json!({
                            "error": "INVALID_CAPITAL_RAW",
                            "message": "capital_raw value exceeds u128 range"
                        })),
                    )
                        .into_response();
                }
            }
        }
    };

    let run_scope = match query.run_id {
        Some(ref r) if !r.trim().is_empty() => Some(r.clone()),
        _ => match store.dashboard().await {
            Ok(dash) => dash
                .get("run_id")
                .and_then(|v| v.as_str())
                .map(|s| s.to_string()),
            Err(_) => None,
        },
    };

    match store
        .get_capital_summary(
            run_scope.as_deref(),
            query.base_token.as_deref(),
            capital_raw_parsed,
        )
        .await
    {
        Ok(v) => (StatusCode::OK, Json(v)).into_response(),
        Err(_) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"status":"STORAGE_FAILURE"})),
        )
            .into_response(),
    }
}

const MAX_EVIDENCE_BYTES: u64 = 10 * 1024 * 1024;

async fn evidence(State(store): State<Store>, Path(id): Path<String>) -> Response {
    if !id
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '_')
    {
        return (StatusCode::BAD_REQUEST, "INVALID_EVIDENCE_ID").into_response();
    }
    match store.get_evidence_file(&id).await {
        Ok(Some((rel_path, expected_sha256))) => {
            let normalized_expected = expected_sha256.to_ascii_lowercase();
            if normalized_expected.len() != 64
                || !normalized_expected.chars().all(|c| c.is_ascii_hexdigit())
            {
                return (StatusCode::BAD_REQUEST, "INVALID_EXPECTED_SHA256").into_response();
            }

            if rel_path.contains("..") || rel_path.starts_with('/') || rel_path.contains('\\') {
                return (StatusCode::FORBIDDEN, "FORBIDDEN_PATH").into_response();
            }

            let evidence_root = std::path::Path::new("data/evidence");
            let canonical_root = match std::fs::canonicalize(evidence_root) {
                Ok(p) => p,
                Err(_) => {
                    let _ = std::fs::create_dir_all(evidence_root);
                    match std::fs::canonicalize(evidence_root) {
                        Ok(p) => p,
                        Err(_) => return (StatusCode::NOT_FOUND, "FILE_NOT_FOUND").into_response(),
                    }
                }
            };

            let clean_rel = rel_path.strip_prefix("data/evidence/").unwrap_or(&rel_path);

            // Component-safe traversal checking each path segment
            let mut current = canonical_root.clone();
            let components: Vec<&str> = clean_rel.split('/').filter(|s| !s.is_empty()).collect();
            if components.is_empty() {
                return (StatusCode::FORBIDDEN, "FORBIDDEN_PATH").into_response();
            }

            for (idx, comp) in components.iter().enumerate() {
                if *comp == "." || *comp == ".." {
                    return (StatusCode::FORBIDDEN, "FORBIDDEN_PATH").into_response();
                }
                current.push(comp);
                match std::fs::symlink_metadata(&current) {
                    Ok(m) => {
                        if m.file_type().is_symlink() {
                            return (StatusCode::FORBIDDEN, "SYMLINK_NOT_ALLOWED").into_response();
                        }
                        if idx < components.len() - 1 && !m.is_dir() {
                            return (StatusCode::NOT_FOUND, "FILE_NOT_FOUND").into_response();
                        }
                    }
                    Err(_) => return (StatusCode::NOT_FOUND, "FILE_NOT_FOUND").into_response(),
                }
            }

            // Canonicalize the final path and verify containment beneath root
            let canonical_target = match std::fs::canonicalize(&current) {
                Ok(p) => p,
                Err(_) => return (StatusCode::NOT_FOUND, "FILE_NOT_FOUND").into_response(),
            };
            if !canonical_target.starts_with(&canonical_root) || canonical_target == canonical_root
            {
                return (StatusCode::FORBIDDEN, "FORBIDDEN_PATH").into_response();
            }

            // Descriptor-based open with O_NOFOLLOW
            let mut open_opts = std::fs::OpenOptions::new();
            open_opts.read(true);
            #[cfg(unix)]
            {
                use std::os::unix::fs::OpenOptionsExt;
                open_opts.custom_flags(0o400000); // O_NOFOLLOW
            }
            let mut file = match open_opts.open(&canonical_target) {
                Ok(f) => f,
                Err(e) => {
                    if e.raw_os_error() == Some(40)
                    /* ELOOP */
                    {
                        return (StatusCode::FORBIDDEN, "SYMLINK_NOT_ALLOWED").into_response();
                    }
                    return (StatusCode::NOT_FOUND, "FILE_NOT_FOUND").into_response();
                }
            };

            // Inspect metadata directly from opened file descriptor
            let meta = match file.metadata() {
                Ok(m) => m,
                Err(_) => return (StatusCode::NOT_FOUND, "FILE_NOT_FOUND").into_response(),
            };
            if !meta.is_file() {
                return (StatusCode::FORBIDDEN, "FORBIDDEN_PATH").into_response();
            }
            if meta.len() > MAX_EVIDENCE_BYTES {
                return (StatusCode::PAYLOAD_TOO_LARGE, "FILE_TOO_LARGE").into_response();
            }

            #[cfg(unix)]
            {
                use std::os::unix::fs::MetadataExt;
                if let Ok(sym_meta) = std::fs::symlink_metadata(&canonical_target) {
                    if sym_meta.ino() != meta.ino() || sym_meta.dev() != meta.dev() {
                        return (StatusCode::CONFLICT, "FILE_SWAP_DETECTED").into_response();
                    }
                }
            }

            // Size-limited read from opened file descriptor and hash exact bytes
            use std::io::Read;
            let mut data = Vec::with_capacity(meta.len().min(MAX_EVIDENCE_BYTES) as usize);
            let mut handle = (&mut file).take(MAX_EVIDENCE_BYTES + 1);
            if handle.read_to_end(&mut data).is_err() {
                return (StatusCode::INTERNAL_SERVER_ERROR, "READ_ERROR").into_response();
            }
            if data.len() as u64 > MAX_EVIDENCE_BYTES {
                return (StatusCode::PAYLOAD_TOO_LARGE, "FILE_TOO_LARGE").into_response();
            }

            use sha2::{Digest, Sha256};
            let mut hasher = Sha256::new();
            hasher.update(&data);
            let actual_sha256 = hex::encode(hasher.finalize());
            if actual_sha256 != normalized_expected {
                return (StatusCode::CONFLICT, "SHA256_MISMATCH").into_response();
            }

            (
                [
                    ("content-type", "application/octet-stream"),
                    ("x-sha256", actual_sha256.as_str()),
                ],
                data,
            )
                .into_response()
        }
        Ok(None) => (StatusCode::NOT_FOUND, "EVIDENCE_NOT_REGISTERED").into_response(),
        Err(_) => (StatusCode::INTERNAL_SERVER_ERROR, "STORAGE_ERROR").into_response(),
    }
}

async fn list_panels() -> impl IntoResponse {
    let mut panels = Vec::new();
    let dir = std::path::Path::new("reports/panel");
    if let Ok(entries) = std::fs::read_dir(dir) {
        let mut paths: Vec<_> = entries.filter_map(|e| e.ok()).map(|e| e.path()).collect();
        paths.sort();
        for p in paths {
            if p.extension().and_then(|ext| ext.to_str()) == Some("json") {
                if let Ok(content) = std::fs::read_to_string(&p) {
                    if let Ok(v) = serde_json::from_str::<serde_json::Value>(&content) {
                        panels.push(serde_json::json!({
                            "page_id": v.get("page_id").and_then(|x| x.as_str()).unwrap_or(""),
                            "title": v.get("title").and_then(|x| x.as_str()).unwrap_or(""),
                            "file": p.file_name().and_then(|x| x.to_str()).unwrap_or(""),
                            "evidence_badge": v.get("evidence_badge").and_then(|x| x.as_str()).unwrap_or("UNKNOWN"),
                        }));
                    }
                }
            }
        }
    }
    (StatusCode::OK, Json(panels))
}

async fn get_panel_by_name(Path(name): Path<String>) -> impl IntoResponse {
    if !name
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
    {
        return (
            StatusCode::BAD_REQUEST,
            Json(serde_json::json!({"status": "ERROR", "reason": "INVALID_NAME"})),
        );
    }
    let p = std::path::PathBuf::from(format!("reports/panel/{}.json", name));
    if !p.exists() {
        return (
            StatusCode::NOT_FOUND,
            Json(serde_json::json!({
                "status": "UNKNOWN",
                "missing_reason": format!("—（未知：文件缺失 reports/panel/{}.json）", name)
            })),
        );
    }
    match std::fs::read_to_string(&p) {
        Ok(content) => match serde_json::from_str::<serde_json::Value>(&content) {
            Ok(v) => (StatusCode::OK, Json(v)),
            Err(e) => (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(
                    serde_json::json!({"status": "ERROR", "reason": format!("INVALID_JSON: {}", e)}),
                ),
            ),
        },
        Err(e) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"status": "ERROR", "reason": format!("READ_ERROR: {}", e)})),
        ),
    }
}

pub fn app_router(store: Store) -> Router {
    Router::new()
        .route(
            "/",
            get(|| async { Html(include_str!("../../ui/index.html")) }),
        )
        .route(
            "/index.html",
            get(|| async { Html(include_str!("../../ui/index.html")) }),
        )
        .route(
            "/demo.html",
            get(|| async { Html(include_str!("../../ui/demo.html")) }),
        )
        .route(
            "/app.js",
            get(|| async {
                (
                    [("content-type", "text/javascript; charset=utf-8")],
                    include_str!("../../ui/app.js"),
                )
            }),
        )
        .route(
            "/style.css",
            get(|| async {
                (
                    [("content-type", "text/css; charset=utf-8")],
                    include_str!("../../ui/style.css"),
                )
            }),
        )
        .route(
            "/healthz",
            get(|| async {
                Json(serde_json::json!({
                    "status": "LIVENESS_OK",
                    "service": "READONLY_DASHBOARD",
                    "liveness_only": true,
                    "readiness": false,
                    "market_ready": false
                }))
            }),
        )
        .route("/api/overview", get(overview))
        .route("/api/providers", get(providers))
        .route("/api/quotas", get(quotas))
        .route("/api/coverage", get(coverage))
        .route("/api/episodes", get(episodes))
        .route("/api/curves", get(curves))
        .route("/api/capital", get(capital))
        .route("/api/evidence/{id}", get(evidence))
        .route("/api/panel", get(list_panels))
        .route("/api/panel/{name}", get(get_panel_by_name))
        .with_state(store)
}

pub async fn serve(store: Store, listen: &str) -> Result<()> {
    let app = app_router(store);
    let addr: std::net::SocketAddr = listen.parse().map_err(|_| AtsError::Config("LISTEN"))?;
    if !addr.ip().is_loopback() {
        return Err(AtsError::Safety("LOOPBACK_ONLY"));
    }
    let listener = tokio::net::TcpListener::bind(addr).await?;
    axum::serve(listener, app)
        .with_graceful_shutdown(async {
            let _ = tokio::signal::ctrl_c().await;
        })
        .await?;
    Ok(())
}
