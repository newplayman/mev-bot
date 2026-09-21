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
    limit: Option<i64>,
    offset: Option<i64>,
}

#[derive(Deserialize)]
struct CurvesQuery {
    episode_id: Option<String>,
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
    let list = serde_json::json!([
        { "venue": "Uniswap V3", "status": "OFFLINE_MODEL_TESTED_ONCHAIN_UNVERIFIED", "catalogued": 1, "eligible": 0, "address_status": "UNVERIFIED" },
        { "venue": "Uniswap V4", "status": "HOOK_VERIFICATION_REQUIRED", "catalogued": 1, "eligible": 0, "address_status": "UNVERIFIED" },
        { "venue": "Fables", "status": "HOOK_VERIFICATION_REQUIRED", "catalogued": 0, "eligible": 0, "address_status": "UNVERIFIED" },
        { "venue": "RamsesX", "status": "FINGERPRINT_VERIFICATION_REQUIRED", "catalogued": 0, "eligible": 0, "address_status": "UNVERIFIED" }
    ]);
    (StatusCode::OK, Json(list))
}

async fn episodes(
    State(store): State<Store>,
    Query(query): Query<EpisodesQuery>,
) -> impl IntoResponse {
    let limit = query.limit.unwrap_or(20).clamp(1, 100);
    let offset = query.offset.unwrap_or(0).max(0);
    match store.get_episodes(limit, offset).await {
        Ok(v) => (StatusCode::OK, Json(v)),
        Err(_) => (StatusCode::INTERNAL_SERVER_ERROR, Json(Vec::new())),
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
    let view = query.view.as_deref();
    match store.get_curves(&ep, view, query.limit, query.offset).await {
        Ok(v) => (StatusCode::OK, Json(serde_json::json!(v))),
        Err(_) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"error": "STORAGE_ERROR"})),
        ),
    }
}

async fn capital(State(store): State<Store>) -> impl IntoResponse {
    match store.get_capital_summary().await {
        Ok(v) => (StatusCode::OK, Json(v)),
        Err(_) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            Json(serde_json::json!({"status":"STORAGE_FAILURE"})),
        ),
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
            if rel_path.contains("..") || rel_path.starts_with('/') || rel_path.contains('\\') {
                return (StatusCode::FORBIDDEN, "FORBIDDEN_PATH").into_response();
            }
            let evidence_root = std::path::Path::new("data/evidence");
            let full_path = if rel_path.starts_with("data/evidence/") {
                std::path::PathBuf::from(&rel_path)
            } else {
                evidence_root.join(&rel_path)
            };

            if let Ok(metadata) = tokio::fs::symlink_metadata(&full_path).await {
                if metadata.file_type().is_symlink() {
                    return (StatusCode::FORBIDDEN, "SYMLINK_NOT_ALLOWED").into_response();
                }
                if metadata.len() > MAX_EVIDENCE_BYTES {
                    return (StatusCode::PAYLOAD_TOO_LARGE, "FILE_TOO_LARGE").into_response();
                }
            } else {
                return (StatusCode::NOT_FOUND, "FILE_NOT_FOUND").into_response();
            }

            if let Ok(data) = tokio::fs::read(&full_path).await {
                use sha2::{Digest, Sha256};
                let mut hasher = Sha256::new();
                hasher.update(&data);
                let actual_sha256 = hex::encode(hasher.finalize());
                if !expected_sha256.is_empty() && actual_sha256 != expected_sha256 {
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
            } else {
                (StatusCode::NOT_FOUND, "FILE_NOT_FOUND").into_response()
            }
        }
        Ok(None) => (StatusCode::NOT_FOUND, "EVIDENCE_NOT_REGISTERED").into_response(),
        Err(_) => (StatusCode::INTERNAL_SERVER_ERROR, "STORAGE_ERROR").into_response(),
    }
}

pub fn app_router(store: Store) -> Router {
    Router::new()
        .route(
            "/",
            get(|| async { Html(include_str!("../../ui/index.html")) }),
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
                    "status":"OK",
                    "service":"READONLY_DASHBOARD",
                    "market_ready":false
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
