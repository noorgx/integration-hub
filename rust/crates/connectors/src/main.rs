//! Connectors: one typed endpoint per outside API, called by Temporal activities.
//!
//! Each provider has a token bucket in Redis, shared by every connector replica, so the hub stays
//! under the provider's rate limit. Responses are mapped to what the workflow needs to know:
//!   200/201 done | 429 + Retry-After: wait that long | 502: retryable | 422: permanent (to the DLQ).

use std::{env, sync::Arc, time::Duration};

use axum::{
    Json, Router,
    extract::State,
    http::{HeaderMap, HeaderValue, StatusCode},
    response::{IntoResponse, Response},
    routing::{get, post},
};
use common::{problem, sign};
use redis::{Script, aio::MultiplexedConnection};
use serde::Deserialize;
use serde_json::{Value, json};

/// Token bucket: KEYS[1] bucket, ARGV = capacity, refill per second, now (ms). Returns 0 if a token was
/// taken, else the milliseconds until the next token.
const BUCKET: &str = r"
local cap = tonumber(ARGV[1]); local rate = tonumber(ARGV[2]); local now = tonumber(ARGV[3])
local s = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(s[1]) or cap; local ts = tonumber(s[2]) or now
tokens = math.min(cap, tokens + (now - ts) * rate / 1000)
local wait = 0
if tokens >= 1 then tokens = tokens - 1 else wait = math.ceil((1 - tokens) * 1000 / rate) end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'ts', now)
redis.call('PEXPIRE', KEYS[1], 60000)
return wait";

#[derive(Clone)]
struct AppState {
    redis: MultiplexedConnection,
    http: reqwest::Client,
    providers: String,
    script: Arc<Script>,
}

struct Limit {
    capacity: u32,
    per_second: u32,
}

fn limit_for(provider: &str) -> Limit {
    // Each slightly under the provider's published limit.
    match provider {
        "crm" => Limit {
            capacity: 40,
            per_second: 40,
        },
        "ledger" => Limit {
            capacity: 80,
            per_second: 80,
        },
        _ => Limit {
            capacity: 200,
            per_second: 200,
        },
    }
}

/// Waits for a token up to 2 s; beyond that hands the wait back to the workflow as 429.
async fn take_token(st: &AppState, provider: &str) -> Result<(), u64> {
    let l = limit_for(provider);
    let mut con = st.redis.clone();
    let mut waited = 0u64;
    loop {
        let now = chrono::Utc::now().timestamp_millis();
        let wait: u64 = st
            .script
            .key(format!("rl:{provider}"))
            .arg(l.capacity)
            .arg(l.per_second)
            .arg(now)
            .invoke_async(&mut con)
            .await
            .unwrap_or(0); // Redis down: fail open, the provider's own 429 still protects it
        if wait == 0 {
            return Ok(());
        }
        if waited + wait > 2000 {
            return Err(wait);
        }
        tokio::time::sleep(Duration::from_millis(wait)).await;
        waited += wait;
    }
}

fn retry_after(ms: u64) -> Response {
    let mut r = problem(StatusCode::TOO_MANY_REQUESTS, "rate limited", None);
    let secs = ms.div_ceil(1000).max(1);
    r.headers_mut()
        .insert("retry-after", HeaderValue::from(secs));
    r
}

/// Maps a provider response to the connector contract.
async fn relay(resp: Result<reqwest::Response, reqwest::Error>) -> Response {
    let resp = match resp {
        Ok(r) => r,
        Err(e) => {
            return problem(
                StatusCode::BAD_GATEWAY,
                "provider unreachable",
                Some(e.to_string()),
            );
        }
    };
    let status = resp.status();
    let ra = resp
        .headers()
        .get("retry-after")
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.parse::<u64>().ok());
    let body: Value = resp.json().await.unwrap_or(Value::Null);
    match status.as_u16() {
        200..=299 => (StatusCode::OK, Json(body)).into_response(),
        429 => retry_after(ra.unwrap_or(1) * 1000),
        400..=499 => problem(
            StatusCode::UNPROCESSABLE_ENTITY,
            "provider rejected request",
            Some(body.to_string()),
        ),
        _ => problem(
            StatusCode::BAD_GATEWAY,
            "provider error",
            Some(format!("{status}: {body}")),
        ),
    }
}

#[derive(Deserialize)]
struct Customer {
    external_id: String,
    email: String,
    name: String,
}

async fn upsert_customer(State(st): State<AppState>, Json(c): Json<Customer>) -> Response {
    if c.external_id.is_empty() || !c.email.contains('@') {
        return problem(StatusCode::UNPROCESSABLE_ENTITY, "invalid customer", None);
    }
    if let Err(wait) = take_token(&st, "crm").await {
        return retry_after(wait);
    }
    let url = format!("{}/crm/customers/{}", st.providers, c.external_id);
    relay(
        st.http
            .put(url)
            .json(&json!({"email": c.email, "name": c.name}))
            .send()
            .await,
    )
    .await
}

#[derive(Deserialize)]
struct Invoice {
    idempotency_key: String,
    customer_id: String,
    amount_cents: i64,
    currency: String,
    memo: String,
}

async fn create_invoice(State(st): State<AppState>, Json(i): Json<Invoice>) -> Response {
    if i.idempotency_key.is_empty() || i.amount_cents <= 0 {
        return problem(StatusCode::UNPROCESSABLE_ENTITY, "invalid invoice", None);
    }
    if let Err(wait) = take_token(&st, "ledger").await {
        return retry_after(wait);
    }
    let url = format!("{}/ledger/invoices", st.providers);
    let body = json!({"customer_id": i.customer_id, "amount_cents": i.amount_cents, "currency": i.currency, "memo": i.memo});
    relay(
        st.http
            .post(url)
            .header("idempotency-key", &i.idempotency_key)
            .json(&body)
            .send()
            .await,
    )
    .await
}

#[derive(Deserialize)]
struct Delivery {
    url: String,
    secret: String,
    event_key: String,
    body: Value,
}

/// Outbound webhook to a subscriber, signed like the providers sign theirs.
async fn deliver(State(st): State<AppState>, Json(d): Json<Delivery>) -> Response {
    let body = serde_json::to_vec(&d.body).unwrap_or_default();
    let sig = sign(d.secret.as_bytes(), chrono::Utc::now().timestamp(), &body);
    let mut headers = HeaderMap::new();
    headers.insert(
        "webhook-signature",
        HeaderValue::from_str(&sig).expect("ascii"),
    );
    headers.insert(
        "webhook-id",
        HeaderValue::from_str(&d.event_key).unwrap_or(HeaderValue::from_static("invalid")),
    );
    headers.insert("content-type", HeaderValue::from_static("application/json"));
    let resp = st
        .http
        .post(&d.url)
        .headers(headers)
        .body(body)
        .timeout(Duration::from_secs(10))
        .send()
        .await;
    match resp {
        Ok(r) if r.status().is_success() => {
            Json(json!({"status": r.status().as_u16()})).into_response()
        }
        Ok(r) if r.status().is_client_error() && r.status() != StatusCode::TOO_MANY_REQUESTS => {
            problem(
                StatusCode::UNPROCESSABLE_ENTITY,
                "subscriber rejected delivery",
                Some(r.status().as_u16().to_string()),
            )
        }
        Ok(r) => problem(
            StatusCode::BAD_GATEWAY,
            "subscriber error",
            Some(r.status().as_u16().to_string()),
        ),
        Err(e) => problem(
            StatusCode::BAD_GATEWAY,
            "subscriber unreachable",
            Some(e.to_string()),
        ),
    }
}

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .json()
        .with_env_filter("info")
        .init();
    let client = redis::Client::open(env::var("REDIS_URL").expect("REDIS_URL")).expect("redis url");
    let redis = client
        .get_multiplexed_async_connection()
        .await
        .expect("redis");
    let st = AppState {
        redis,
        http: reqwest::Client::builder()
            .timeout(Duration::from_secs(15))
            .pool_max_idle_per_host(64)
            .build()
            .expect("http"),
        providers: env::var("PROVIDERS_URL").expect("PROVIDERS_URL"),
        script: Arc::new(Script::new(BUCKET)),
    };
    let app = Router::new()
        .route("/crm/customers", post(upsert_customer))
        .route("/ledger/invoices", post(create_invoice))
        .route("/deliver", post(deliver))
        .route("/health", get(|| async { "ok" }))
        .layer(tower_http::trace::TraceLayer::new_for_http())
        .with_state(st);
    let listener = tokio::net::TcpListener::bind("0.0.0.0:8081")
        .await
        .expect("bind");
    tracing::info!("connectors listening on 8081");
    axum::serve(listener, app).await.expect("serve");
}
