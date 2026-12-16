// Activities do the I/O. Connector answers become Temporal retry semantics:
//   429 + Retry-After -> retry after exactly that delay; 502 -> retry with backoff; 422 -> permanent.
import { ApplicationFailure } from '@temporalio/activity';
import { Pool } from 'pg';
import type { DeadLetter, DeliveryInput, Subscription } from './types';

const CONNECTORS = process.env.CONNECTORS_URL ?? 'http://connectors:8081';
export const pool = new Pool({ connectionString: process.env.DATABASE_URL, max: 20 });

async function call(path: string, body: unknown): Promise<any> {
  let resp: Response;
  try {
    resp = await fetch(`${CONNECTORS}${path}`, {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
      signal: AbortSignal.timeout(25_000),
    });
  } catch (e) {
    throw ApplicationFailure.retryable(`connector unreachable: ${(e as Error).message}`, 'TransientError');
  }
  const text = await resp.text();
  if (resp.ok) return text ? JSON.parse(text) : {};
  if (resp.status === 429) {
    const secs = Number(resp.headers.get('retry-after') ?? '1');
    throw ApplicationFailure.create({ message: 'rate limited', type: 'RateLimited', nextRetryDelay: `${Math.max(1, secs)}s` });
  }
  if (resp.status === 422) throw ApplicationFailure.nonRetryable(text.slice(0, 400), 'PermanentError');
  throw ApplicationFailure.retryable(`${resp.status}: ${text.slice(0, 300)}`, 'TransientError');
}

export async function upsertCustomer(c: { external_id: string; email: string; name: string }): Promise<void> {
  await call('/crm/customers', c);
}

export async function createInvoice(i: {
  idempotency_key: string; customer_id: string; amount_cents: number; currency: string; memo: string;
}): Promise<{ invoice_id: string }> {
  return call('/ledger/invoices', i);
}

export async function deliverOnce(d: DeliveryInput): Promise<number> {
  const r = await call('/deliver', { url: d.subscription.url, secret: d.subscription.secret, event_key: d.eventKey, body: d.body });
  return r.status;
}

export async function markStatus(provider: string, eventId: string, status: 'done' | 'dead', invoiceId: string | null) {
  const c = await pool.connect();
  try {
    await c.query('BEGIN');
    await c.query('UPDATE inbox SET status = $3 WHERE provider = $1 AND event_id = $2', [provider, eventId, status]);
    await c.query('SELECT audit_append($1, $2, $3, $4)', [
      'workflow', status === 'done' ? 'payment.synced' : 'payment.dead', `${provider}:${eventId}`, { invoice_id: invoiceId },
    ]);
    await c.query('COMMIT');
  } catch (e) {
    await c.query('ROLLBACK');
    throw e;
  } finally {
    c.release();
  }
}

export async function subscriptionsFor(eventType: string): Promise<Subscription[]> {
  const r = await pool.query('SELECT id, url, secret FROM subscriptions WHERE active AND $1 = ANY(event_types)', [eventType]);
  return r.rows;
}

export async function recordDelivery(subId: string, eventKey: string, attempt: number, status: string,
                                     httpStatus: number | null, error: string | null) {
  await pool.query(
    `INSERT INTO deliveries (subscription_id, event_key, attempts, status, last_status, last_error)
     VALUES ($1, $2, $3, $4, $5, $6)
     ON CONFLICT (subscription_id, event_key) DO UPDATE
       SET attempts = GREATEST(deliveries.attempts, EXCLUDED.attempts), status = EXCLUDED.status,
           last_status = EXCLUDED.last_status, last_error = EXCLUDED.last_error, updated_at = now()`,
    [subId, eventKey, attempt, status, httpStatus, error]);
}

export async function recordDeadLetter(d: DeadLetter) {
  const c = await pool.connect();
  try {
    await c.query('BEGIN');
    // One open dead letter per ref: a retried activity does not file it twice.
    await c.query(
      `INSERT INTO dead_letters (kind, ref, workflow_id, reason, attempts, payload) VALUES ($1, $2, $3, $4, $5, $6)
       ON CONFLICT (kind, ref) WHERE replayed_at IS NULL DO NOTHING`,
      [d.kind, d.ref, d.workflowId, d.reason, d.attempts, JSON.stringify(d.payload)]);
    await c.query('SELECT audit_append($1, $2, $3, $4)', ['workflow', 'dead_letter.created', d.ref, { reason: d.reason }]);
    await c.query('COMMIT');
  } catch (e) {
    await c.query('ROLLBACK');
    throw e;
  } finally {
    c.release();
  }
}
