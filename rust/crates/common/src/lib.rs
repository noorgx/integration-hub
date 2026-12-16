//! Shared pieces: webhook signatures (both directions) and RFC 9457 problem responses.

use axum::{
    Json,
    http::{StatusCode, header},
    response::{IntoResponse, Response},
};
use hmac::{Hmac, KeyInit, Mac};
use serde::Serialize;
use sha2::Sha256;

type HmacSha256 = Hmac<Sha256>;

/// Maximum age of a signed request: older timestamps are refused (replay protection).
pub const SIGNATURE_TOLERANCE_SECS: i64 = 300;

#[derive(Debug, PartialEq, Eq)]
pub enum SignatureError {
    Malformed,
    Expired,
    Mismatch,
}

/// `t=<unix seconds>,v1=<hex>` where v1 = HMAC-SHA256(secret, "<t>.<body>").
pub fn sign(secret: &[u8], timestamp: i64, body: &[u8]) -> String {
    let mut mac = HmacSha256::new_from_slice(secret).expect("any key length works for HMAC");
    mac.update(timestamp.to_string().as_bytes());
    mac.update(b".");
    mac.update(body);
    format!(
        "t={timestamp},v1={}",
        hex::encode(mac.finalize().into_bytes())
    )
}

/// Constant-time check of a signature header against the body.
pub fn verify(secret: &[u8], header: &str, body: &[u8], now: i64) -> Result<(), SignatureError> {
    let mut ts = None;
    let mut sig = None;
    for part in header.split(',') {
        match part.trim().split_once('=') {
            Some(("t", v)) => ts = v.parse::<i64>().ok(),
            Some(("v1", v)) => sig = hex::decode(v).ok(),
            _ => {}
        }
    }
    let (Some(ts), Some(sig)) = (ts, sig) else {
        return Err(SignatureError::Malformed);
    };
    if (now - ts).abs() > SIGNATURE_TOLERANCE_SECS {
        return Err(SignatureError::Expired);
    }
    let mut mac = HmacSha256::new_from_slice(secret).expect("any key length works for HMAC");
    mac.update(ts.to_string().as_bytes());
    mac.update(b".");
    mac.update(body);
    mac.verify_slice(&sig).map_err(|_| SignatureError::Mismatch)
}

#[derive(Serialize)]
pub struct Problem {
    #[serde(rename = "type")]
    pub kind: String,
    pub title: String,
    pub status: u16,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

pub fn problem(status: StatusCode, title: &str, detail: impl Into<Option<String>>) -> Response {
    let body = Problem {
        kind: "about:blank".into(),
        title: title.into(),
        status: status.as_u16(),
        detail: detail.into(),
    };
    (
        status,
        [(header::CONTENT_TYPE, "application/problem+json")],
        Json(body),
    )
        .into_response()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn round_trip() {
        let h = sign(b"s3cret", 1_000, b"{\"id\":1}");
        assert_eq!(verify(b"s3cret", &h, b"{\"id\":1}", 1_010), Ok(()));
    }

    #[test]
    fn wrong_secret_or_body_fails() {
        let h = sign(b"s3cret", 1_000, b"{}");
        assert_eq!(
            verify(b"other", &h, b"{}", 1_000),
            Err(SignatureError::Mismatch)
        );
        assert_eq!(
            verify(b"s3cret", &h, b"{ }", 1_000),
            Err(SignatureError::Mismatch)
        );
    }

    #[test]
    fn old_timestamp_is_refused() {
        let h = sign(b"s3cret", 1_000, b"{}");
        assert_eq!(
            verify(b"s3cret", &h, b"{}", 1_000 + SIGNATURE_TOLERANCE_SECS + 1),
            Err(SignatureError::Expired)
        );
    }

    #[test]
    fn malformed_header() {
        assert_eq!(
            verify(b"k", "v1=zz", b"{}", 0),
            Err(SignatureError::Malformed)
        );
        assert_eq!(
            verify(b"k", "garbage", b"{}", 0),
            Err(SignatureError::Malformed)
        );
    }
}
