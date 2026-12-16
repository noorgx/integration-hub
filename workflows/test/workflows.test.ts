import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { ApplicationFailure } from '@temporalio/activity';
import { TestWorkflowEnvironment } from '@temporalio/testing';
import { Worker } from '@temporalio/worker';
import type { DeadLetter, DeliveryInput, PaymentEvent } from '../src/types';

let env: TestWorkflowEnvironment;
before(async () => { env = await TestWorkflowEnvironment.createTimeSkipping(); });
after(async () => { await env?.teardown(); });

const event = (currency = 'EUR'): PaymentEvent => ({
  provider: 'payflow', eventId: 'evt_1', workflowId: 'payflow:evt_1',
  payload: { id: 'evt_1', type: 'payment.succeeded', data: { amount_cents: 1200, currency, customer: { external_id: 'cus_1', email: 'a@example.com', name: 'A' } } },
});

function recorder() {
  const log = { keys: [] as string[], status: [] as string[], dead: [] as DeadLetter[], deliveries: [] as [number, string][], crmCalls: 0 };
  return log;
}

async function run(acts: Record<string, (...a: any[]) => Promise<any>>, fn: (taskQueue: string) => Promise<any>) {
  const taskQueue = `tq-${Math.random()}`;
  const worker = await Worker.create({
    connection: env.nativeConnection, taskQueue, workflowsPath: require.resolve('../src/workflows'), activities: acts,
  });
  return worker.runUntil(fn(taskQueue));
}

const base = (log: ReturnType<typeof recorder>) => ({
  upsertCustomer: async () => { log.crmCalls++; },
  createInvoice: async (i: { idempotency_key: string }) => { log.keys.push(i.idempotency_key); return { invoice_id: 'inv_1' }; },
  markStatus: async (_p: string, _e: string, s: string) => { log.status.push(s); },
  subscriptionsFor: async () => [],
  recordDeadLetter: async (d: DeadLetter) => { log.dead.push(d); },
  recordDelivery: async (_s: string, _k: string, attempt: number, status: string) => { log.deliveries.push([attempt, status]); },
  deliverOnce: async () => 200,
});

test('payment syncs: customer, invoice, done', async () => {
  const log = recorder();
  const r = await run(base(log), (tq) => env.client.workflow.execute('paymentSync', { taskQueue: tq, workflowId: 'w1', args: [event()] }));
  assert.equal(r, 'done');
  assert.deepEqual(log.keys, ['payflow:evt_1']);
  assert.deepEqual(log.status, ['done']);
});

test('transient ledger errors retry with the same idempotency key', async () => {
  const log = recorder();
  let n = 0;
  const acts = { ...base(log), createInvoice: async (i: { idempotency_key: string }) => {
    log.keys.push(i.idempotency_key);
    if (++n < 3) throw ApplicationFailure.retryable('500 from ledger', 'TransientError');
    return { invoice_id: 'inv_1' };
  } };
  const r = await run(acts, (tq) => env.client.workflow.execute('paymentSync', { taskQueue: tq, workflowId: 'w2', args: [event()] }));
  assert.equal(r, 'done');
  assert.deepEqual(log.keys, ['payflow:evt_1', 'payflow:evt_1', 'payflow:evt_1']);
});

test('a 429 waits for Retry-After and then succeeds', async () => {
  const log = recorder();
  let n = 0;
  const acts = { ...base(log), upsertCustomer: async () => {
    log.crmCalls++;
    if (++n === 1) throw ApplicationFailure.create({ message: 'rate limited', type: 'RateLimited', nextRetryDelay: '7s' });
  } };
  const r = await run(acts, (tq) => env.client.workflow.execute('paymentSync', { taskQueue: tq, workflowId: 'w3', args: [event()] }));
  assert.equal(r, 'done');
  assert.equal(log.crmCalls, 2);
});

test('a permanent error goes to the dead-letter queue after one attempt', async () => {
  const log = recorder();
  let calls = 0;
  const acts = { ...base(log), createInvoice: async () => {
    calls++;
    throw ApplicationFailure.nonRetryable('unsupported currency XXX', 'PermanentError');
  } };
  const r = await run(acts, (tq) => env.client.workflow.execute('paymentSync', { taskQueue: tq, workflowId: 'w4', args: [event('XXX')] }));
  assert.equal(r, 'dead');
  assert.equal(calls, 1);
  assert.equal(log.dead.length, 1);
  assert.equal(log.dead[0].kind, 'payment_sync');
  assert.equal(log.dead[0].attempts, 1);
  assert.match(log.dead[0].reason, /PermanentError/);
  assert.deepEqual(log.status, ['dead']);
});

const delivery: DeliveryInput = {
  subscription: { id: 'sub_1', url: 'http://x', secret: 's' }, eventKey: 'invoice.created:payflow:evt_1',
  body: { type: 'invoice.created' }, maxAttempts: 5, backoffBaseMs: 2000,
};

test('outbound delivery backs off with durable timers until it succeeds', async () => {
  const log = recorder();
  let n = 0;
  const acts = { ...base(log), deliverOnce: async () => {
    if (++n < 4) throw ApplicationFailure.retryable('503', 'TransientError');
    return 200;
  } };
  const t0 = await env.currentTimeMs();
  const r = await run(acts, (tq) => env.client.workflow.execute('deliverWebhook', { taskQueue: tq, workflowId: 'd1', args: [delivery] }));
  const waited = (await env.currentTimeMs()) - t0;
  assert.equal(r, 'delivered');
  assert.deepEqual(log.deliveries.map((d) => d[1]), ['pending', 'pending', 'pending', 'delivered']);
  assert.ok(waited >= 2000 + 4000 + 8000, `backoff skipped through ${waited} ms of workflow time`);
});

test('outbound delivery dead-letters after the last attempt', async () => {
  const log = recorder();
  const acts = { ...base(log), deliverOnce: async () => { throw ApplicationFailure.retryable('503', 'TransientError'); } };
  const r = await run(acts, (tq) => env.client.workflow.execute('deliverWebhook', { taskQueue: tq, workflowId: 'd2', args: [delivery] }));
  assert.equal(r, 'dead');
  assert.equal(log.dead.length, 1);
  assert.equal(log.dead[0].kind, 'delivery');
  assert.equal(log.deliveries.at(-1)?.[1], 'dead');
});
