// Workflows are deterministic: all I/O happens in activities. Temporal persists every step, so a
// worker crash resumes the workflow where it stopped, and timers survive restarts.
import {
  ActivityFailure,
  ApplicationFailure,
  ParentClosePolicy,
  proxyActivities,
  sleep,
  startChild,
  workflowInfo,
} from '@temporalio/workflow';
import type { RetryPolicy } from '@temporalio/common';
import type * as acts from './activities';
import type { DeliveryInput, PaymentEvent } from './types';

export const SYNC_RETRY: RetryPolicy & { maximumAttempts: number } = {
  initialInterval: '1s',
  backoffCoefficient: 2,
  maximumInterval: '30s',
  maximumAttempts: 8,
  nonRetryableErrorTypes: ['PermanentError'],
};

const provider = proxyActivities<typeof acts>({ startToCloseTimeout: '30s', retry: SYNC_RETRY });
const store = proxyActivities<typeof acts>({ startToCloseTimeout: '10s', retry: { maximumAttempts: 30 } });
const once = proxyActivities<typeof acts>({ startToCloseTimeout: '15s', retry: { maximumAttempts: 1 } });

function reasonOf(err: unknown): string {
  if (err instanceof ActivityFailure && err.cause instanceof ApplicationFailure) {
    return `${err.cause.type}: ${err.cause.message}`.slice(0, 500);
  }
  return String((err as Error)?.message ?? err).slice(0, 500);
}

/** Payment succeeded -> customer in the CRM -> invoice in the ledger -> notify subscribers. */
export async function paymentSync(event: PaymentEvent, options = { deliveryBackoffMs: 2000 }): Promise<string> {
  const { data } = event.payload;
  const ref = `${event.provider}:${event.eventId}`;
  try {
    await provider.upsertCustomer(data.customer);
    // Same key on every retry and on a replay: the ledger creates the invoice once.
    const invoice = await provider.createInvoice({
      idempotency_key: ref,
      customer_id: data.customer.external_id,
      amount_cents: data.amount_cents,
      currency: data.currency,
      memo: `payment ${event.eventId}`,
    });
    await store.markStatus(event.provider, event.eventId, 'done', invoice.invoice_id);
    for (const sub of await store.subscriptionsFor('invoice.created')) {
      await startChild(deliverWebhook, {
        workflowId: `deliver:${sub.id}:${ref}`,
        parentClosePolicy: ParentClosePolicy.ABANDON,
        args: [{
          subscription: sub,
          eventKey: `invoice.created:${ref}`,
          body: { type: 'invoice.created', invoice_id: invoice.invoice_id, payment: event.eventId, amount_cents: data.amount_cents },
          maxAttempts: 10,
          backoffBaseMs: options.deliveryBackoffMs,
        }],
      });
    }
    return 'done';
  } catch (err) {
    if (!(err instanceof ActivityFailure)) throw err;
    const permanent = err.cause instanceof ApplicationFailure && err.cause.nonRetryable;
    await store.recordDeadLetter({
      kind: 'payment_sync', ref, workflowId: workflowInfo().workflowId, reason: reasonOf(err),
      attempts: permanent ? 1 : SYNC_RETRY.maximumAttempts, payload: event,
    });
    await store.markStatus(event.provider, event.eventId, 'dead', null);
    return 'dead';
  }
}

/** Outbound webhook with durable backoff: each attempt is recorded; after the last one, a dead letter. */
export async function deliverWebhook(input: DeliveryInput): Promise<string> {
  const ref = `${input.subscription.id}:${input.eventKey}`;
  let reason = '';
  for (let attempt = 1; attempt <= input.maxAttempts; attempt++) {
    try {
      const status = await once.deliverOnce(input);
      await store.recordDelivery(input.subscription.id, input.eventKey, attempt, 'delivered', status, null);
      return 'delivered';
    } catch (err) {
      reason = reasonOf(err);
      const permanent = err instanceof ActivityFailure && err.cause instanceof ApplicationFailure && err.cause.nonRetryable;
      await store.recordDelivery(input.subscription.id, input.eventKey, attempt, permanent ? 'dead' : 'pending', null, reason);
      if (permanent) break;
      // 2 s, 4 s, 8 s ... capped at 30 min; a durable timer, not a thread sleeping.
      await sleep(Math.min(input.backoffBaseMs * 2 ** (attempt - 1), 30 * 60 * 1000));
    }
  }
  await store.recordDeadLetter({ kind: 'delivery', ref, workflowId: workflowInfo().workflowId, reason, attempts: input.maxAttempts, payload: input });
  await store.recordDelivery(input.subscription.id, input.eventKey, input.maxAttempts, 'dead', null, reason);
  return 'dead';
}
