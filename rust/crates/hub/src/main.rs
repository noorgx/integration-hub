//! Hub: webhook intake (exactly once per provider event) and the operator API.
//!
//! Intake commits the event, a NOTIFY and an audit entry in one transaction; the dispatcher
//! (Temporal client) starts the workflow from that outbox. A provider sending the same event again
//! gets 208 and creates no new work.

use std::{collections::HashMap, env, sync::Arc};

use axum::{
    Json, Router,
    body::Bytes,
    extract::{DefaultBodyLimit, Path, Query, State},
    http::{HeaderMap, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use chrono::{DateTime, Utc};
use common::{SignatureError, problem, verify};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use sqlx::{PgPool, Row, postgres::PgPoolOptions};

#[derive(Clone)]
struct AppState {
    db: PgPool,
    secrets: Arc<HashMap<String, Vec<u8>>>,
}

#[derive(Deserialize)]
struct ProviderEvent {
    id: String,
    #[serde(rename = "type")]
    kind: String,
}

#[derive(Serialize)]
struct Intake {
    event_id: String,
    workflow_id: String,
    duplicate: bool,
}

async fn receive(
    State(st): State<AppState>,
    Path(provider): Path<String>,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let Some(secret) = st.secrets.get(&provider) else {
        return problem(StatusCode::NOT_FOUND, "unknown provider", None);
    };
    let Some(sig) = headers
        .get("webhook-signature")
        .and_then(|v| v.to_str().ok())
    else {
        return problem(StatusCode::UNAUTHORIZED, "missing signature", None);
    };
    match verify(secret, sig, &body, Utc::now().timestamp()) {
        Ok(()) => {}
        Err(SignatureError::Expired) => {
            return problem(StatusCode::UNAUTHORIZED, "signature expired", None);
        }
        Err(_) => return problem(StatusCode::UNAUTHORIZED, "bad signature", None),
    }
    let payload: Value = match serde_json::from_slice(&body) {
        Ok(v) => v,
        Err(e) => return problem(StatusCode::BAD_REQUEST, "invalid JSON", Some(e.to_string())),
    };
    let event: ProviderEvent = match serde_json::from_value(payload.clone()) {
        Ok(e) => e,
        Err(e) => {
            return problem(
                StatusCode::BAD_REQUEST,
                "invalid event",
                Some(e.to_string()),
            );
        }
    };
    if event.id.is_empty() || event.id.len() > 128 || event.kind.is_empty() || event.kind.len() > 64
    {
        return problem(
            StatusCode::BAD_REQUEST,
            "invalid event",
            Some("id 1-128 chars, type 1-64 chars".into()),
        );
    }
    let workflow_id = format!("{provider}:{}", event.id);
    let result = async {
        let mut tx = st.db.begin().await?;
        // One statement decides first-or-duplicate: the primary key (provider, event_id).
        let row = sqlx::query(
            "INSERT INTO inbox (provider, event_id, event_type, payload, workflow_id)
             VALUES ($1, $2, $3, $4, $5)
             ON CONFLICT (provider, event_id) DO UPDATE SET deliveries = inbox.deliveries + 1
             RETURNING (xmax = 0) AS inserted",
        )
        .bind(&provider)
        .bind(&event.id)
        .bind(&event.kind)
        .bind(&payload)
        .bind(&workflow_id)
        .fetch_one(&mut *tx)
        .await?;
        let inserted: bool = row.get("inserted");
        let action = if inserted {
            "webhook.accepted"
        } else {
            "webhook.duplicate"
        };
        sqlx::query("SELECT audit_append($1, $2, $3, $4)")
            .bind(&provider)
            .bind(action)
            .bind(&workflow_id)
            .bind(json!({"type": event.kind}))
            .execute(&mut *tx)
            .await?;
        if inserted {
            sqlx::query("SELECT pg_notify('inbox', $1)")
                .bind(&workflow_id)
                .execute(&mut *tx)
                .await?;
        }
        tx.commit().await?;
        Ok::<bool, sqlx::Error>(inserted)
    }
    .await;
    match result {
        Ok(inserted) => {
            let status = if inserted {
                StatusCode::OK
            } else {
                StatusCode::ALREADY_REPORTED
            };
            (
                status,
                Json(Intake {
                    event_id: event.id,
                    workflow_id,
                    duplicate: !inserted,
                }),
            )
                .into_response()
        }
        Err(e) => {
            tracing::error!(error = %e, "intake failed");
            // 503 makes the provider retry later; nothing was committed.
            problem(StatusCode::SERVICE_UNAVAILABLE, "try again", None)
        }
    }
}

#[derive(Deserialize)]
struct EventQuery {
    status: Option<String>,
    limit: Option<i64>,
}

#[derive(Serialize)]
struct EventRow {
    provider: String,
    event_id: String,
    event_type: String,
    status: String,
    deliveries: i32,
    received_at: DateTime<Utc>,
}

async fn list_events(State(st): State<AppState>, Query(q): Query<EventQuery>) -> Response {
    let limit = q.limit.unwrap_or(50);
    if !(1..=200).contains(&limit) {
        return problem(StatusCode::BAD_REQUEST, "limit must be 1-200", None);
    }
    if let Some(s) = &q.status
        && !["accepted", "done", "dead"].contains(&s.as_str())
    {
        return problem(StatusCode::BAD_REQUEST, "unknown status", None);
    }
    let rows = sqlx::query(
        "SELECT provider, event_id, event_type, status, deliveries, received_at FROM inbox
         WHERE ($1::text IS NULL OR status = $1) ORDER BY received_at DESC LIMIT $2",
    )
    .bind(&q.status)
    .bind(limit)
    .fetch_all(&st.db)
    .await;
    match rows {
        Ok(rows) => Json(
            rows.iter()
                .map(|r| EventRow {
                    provider: r.get("provider"),
                    event_id: r.get("event_id"),
                    event_type: r.get("event_type"),
                    status: r.get("status"),
                    deliveries: r.get("deliveries"),
                    received_at: r.get("received_at"),
                })
                .collect::<Vec<_>>(),
        )
        .into_response(),
        Err(e) => db_error(e),
    }
}

async fn list_dead_letters(State(st): State<AppState>) -> Response {
    let rows = sqlx::query(
        "SELECT id, kind, ref, reason, attempts, created_at FROM dead_letters WHERE replayed_at IS NULL
         ORDER BY id DESC LIMIT 200",
    )
    .fetch_all(&st.db)
    .await;
    match rows {
        Ok(rows) => Json(
            rows.iter()
                .map(|r| {
                    json!({"id": r.get::<i64, _>("id"), "kind": r.get::<String, _>("kind"), "ref": r.get::<String, _>("ref"),
                           "reason": r.get::<String, _>("reason"), "attempts": r.get::<i32, _>("attempts"),
                           "created_at": r.get::<DateTime<Utc>, _>("created_at")})
                })
                .collect::<Vec<_>>(),
        )
        .into_response(),
        Err(e) => db_error(e),
    }
}

async fn replay(State(st): State<AppState>, Path(id): Path<i64>) -> Response {
    let result = async {
        let mut tx = st.db.begin().await?;
        let row = sqlx::query(
            "SELECT replayed_at IS NOT NULL AS done FROM dead_letters WHERE id = $1 FOR UPDATE",
        )
        .bind(id)
        .fetch_optional(&mut *tx)
        .await?;
        let Some(row) = row else {
            return Ok(Err(StatusCode::NOT_FOUND));
        };
        if row.get::<bool, _>("done") {
            return Ok(Err(StatusCode::CONFLICT));
        }
        let workflow_id = format!("replay:{id}");
        sqlx::query(
            "UPDATE dead_letters SET replayed_at = now(), replay_workflow_id = $2 WHERE id = $1",
        )
        .bind(id)
        .bind(&workflow_id)
        .execute(&mut *tx)
        .await?;
        sqlx::query("INSERT INTO commands (kind, payload) VALUES ('replay', $1)")
            .bind(json!({"dead_letter_id": id, "workflow_id": workflow_id}))
            .execute(&mut *tx)
            .await?;
        sqlx::query("SELECT audit_append('operator', 'dead_letter.replay', $1, '{}')")
            .bind(format!("dead_letter:{id}"))
            .execute(&mut *tx)
            .await?;
        sqlx::query("SELECT pg_notify('commands', $1)")
            .bind(&workflow_id)
            .execute(&mut *tx)
            .await?;
        tx.commit().await?;
        Ok::<_, sqlx::Error>(Ok(workflow_id))
    }
    .await;
    match result {
        Ok(Ok(workflow_id)) => (
            StatusCode::ACCEPTED,
            Json(json!({"id": id, "workflow_id": workflow_id})),
        )
            .into_response(),
        Ok(Err(StatusCode::NOT_FOUND)) => {
            problem(StatusCode::NOT_FOUND, "no such dead letter", None)
        }
        Ok(Err(_)) => problem(StatusCode::CONFLICT, "already replayed", None),
        Err(e) => db_error(e),
    }
}

async fn verify_audit(State(st): State<AppState>) -> Response {
    let row = sqlx::query("SELECT (SELECT count(*) FROM audit_log) AS n, audit_verify() AS broken")
        .fetch_one(&st.db)
        .await;
    match row {
        Ok(r) => {
            let broken: Option<i64> = r.get("broken");
            Json(json!({"entries": r.get::<i64, _>("n"), "intact": broken.is_none(), "first_broken_seq": broken})).into_response()
        }
        Err(e) => db_error(e),
    }
}

#[derive(Deserialize)]
struct NewSubscription {
    url: String,
    event_types: Vec<String>,
}

async fn create_subscription(
    State(st): State<AppState>,
    Json(s): Json<NewSubscription>,
) -> Response {
    let url_ok =
        (s.url.starts_with("http://") || s.url.starts_with("https://")) && s.url.len() <= 512;
    let types_ok = !s.event_types.is_empty()
        && s.event_types
            .iter()
            .all(|t| t == "invoice.created" || t == "payment.dead");
    if !url_ok || !types_ok {
        return problem(
            StatusCode::BAD_REQUEST,
            "invalid subscription",
            Some("http(s) url; event types invoice.created, payment.dead".into()),
        );
    }
    let secret = hex::encode(rand::random::<[u8; 24]>());
    let row = sqlx::query(
        "INSERT INTO subscriptions (url, secret, event_types) VALUES ($1, $2, $3) RETURNING id",
    )
    .bind(&s.url)
    .bind(&secret)
    .bind(&s.event_types)
    .fetch_one(&st.db)
    .await;
    match row {
        Ok(r) => {
            let id: uuid::Uuid = r.get("id");
            (
                StatusCode::CREATED,
                Json(
                    json!({"id": id, "url": s.url, "event_types": s.event_types, "secret": secret}),
                ),
            )
                .into_response()
        }
        Err(e) => db_error(e),
    }
}

async fn stats(State(st): State<AppState>) -> Response {
    let row = sqlx::query(
        "SELECT (SELECT count(*) FROM inbox) AS events,
                (SELECT coalesce(sum(deliveries), 0)::bigint FROM inbox) AS deliveries_received,
                (SELECT count(*) FROM inbox WHERE status = 'done') AS done,
                (SELECT count(*) FROM inbox WHERE status = 'dead') AS dead,
                (SELECT count(*) FROM inbox WHERE started_at IS NULL) AS not_started,
                (SELECT count(*) FROM dead_letters WHERE replayed_at IS NULL) AS dead_letters_open,
                (SELECT count(*) FROM deliveries WHERE status = 'delivered') AS outbound_delivered,
                (SELECT count(*) FROM audit_log) AS audit_entries",
    )
    .fetch_one(&st.db)
    .await;
    match row {
        Ok(r) => {
            let keys = [
                "events",
                "deliveries_received",
                "done",
                "dead",
                "not_started",
                "dead_letters_open",
                "outbound_delivered",
                "audit_entries",
            ];
            Json(
                keys.iter()
                    .map(|k| (k.to_string(), r.get::<i64, _>(*k)))
                    .collect::<HashMap<_, _>>(),
            )
            .into_response()
        }
        Err(e) => db_error(e),
    }
}

fn db_error(e: sqlx::Error) -> Response {
    tracing::error!(error = %e, "database error");
    problem(
        StatusCode::SERVICE_UNAVAILABLE,
        "database unavailable",
        None,
    )
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .json()
        .with_env_filter("info")
        .init();
    let db = PgPoolOptions::new()
        .max_connections(
            env::var("DB_POOL")
                .ok()
                .and_then(|v| v.parse().ok())
                .unwrap_or(20),
        )
        .connect(&env::var("DATABASE_URL").expect("DATABASE_URL"))
        .await
        .expect("database");
    let secrets: HashMap<String, Vec<u8>> = ["payflow", "crm", "ledger"]
        .iter()
        .filter_map(|p| {
            env::var(format!("SECRET_{}", p.to_uppercase()))
                .ok()
                .map(|s| (p.to_string(), s.into_bytes()))
        })
        .collect();
    let st = AppState {
        db,
        secrets: Arc::new(secrets),
    };
    let app = Router::new()
        .route("/webhooks/{provider}", post(receive))
        .route("/api/events", get(list_events))
        .route("/api/dead-letters", get(list_dead_letters))
        .route("/api/dead-letters/{id}/replay", post(replay))
        .route("/api/audit/verify", get(verify_audit))
        .route("/api/subscriptions", post(create_subscription))
        .route("/api/stats", get(stats))
        .route("/health", get(|| async { "ok" }))
        // Static operator page; it calls /api with the operator key (checked by Kong).
        .route(
            "/admin",
            get(|| async { axum::response::Html(include_str!("admin.html")) }),
        )
        .layer(DefaultBodyLimit::max(256 * 1024))
        .layer(tower_http::trace::TraceLayer::new_for_http())
        .with_state(st);
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8080")
        .await
        .expect("bind");
    tracing::info!("hub listening on 8080");
    axum::serve(listener, app)
        .with_graceful_shutdown(async {
            tokio::signal::ctrl_c().await.ok();
        })
        .await
        .expect("serve");
}
