// Outbox reader: starts a workflow for every inbox row and replay command not started yet.
// LISTEN/NOTIFY for speed, a sweep every 5 s for anything missed (dispatcher restarts, Temporal down).
// REJECT_DUPLICATE: a workflow id runs at most once, ever, so a slow or repeated start is harmless.
import { Client, Connection, WorkflowExecutionAlreadyStartedError, WorkflowIdReusePolicy } from '@temporalio/client';
import { Client as PgClient, Pool } from 'pg';
import type { deliverWebhook, paymentSync } from './workflows'; // types only: workflow code runs in the worker

const pool = new Pool({ connectionString: process.env.DATABASE_URL, max: 10 });
const backoff = { deliveryBackoffMs: Number(process.env.DELIVERY_BACKOFF_MS ?? 2000) };
let running = false;
let again = false;

async function start(client: Client, workflowId: string, run: () => Promise<unknown>): Promise<boolean> {
  try {
    await run();
    return true;
  } catch (e) {
    if (e instanceof WorkflowExecutionAlreadyStartedError) return true; // started before: fine
    console.error(`start ${workflowId} failed`, (e as Error).message);
    return false;
  }
}

async function drain(client: Client) {
  if (running) { again = true; return; }
  running = true;
  try {
    do {
      again = false;
      const inbox = await pool.query(
        `SELECT provider, event_id, workflow_id, payload FROM inbox WHERE started_at IS NULL
         ORDER BY received_at LIMIT 500`);
      await Promise.all(inbox.rows.map(async (r) => {
        const ok = await start(client, r.workflow_id, () => client.workflow.start<typeof paymentSync>('paymentSync', {
          taskQueue: 'hub', workflowId: r.workflow_id, workflowIdReusePolicy: WorkflowIdReusePolicy.REJECT_DUPLICATE,
          args: [{ provider: r.provider, eventId: r.event_id, workflowId: r.workflow_id, payload: r.payload }, backoff],
        }));
        if (ok) await pool.query('UPDATE inbox SET started_at = now() WHERE provider = $1 AND event_id = $2', [r.provider, r.event_id]);
      }));
      const cmds = await pool.query(
        `SELECT c.id, c.payload, d.kind, d.payload AS original FROM commands c
         JOIN dead_letters d ON d.id = (c.payload->>'dead_letter_id')::bigint
         WHERE c.started_at IS NULL ORDER BY c.id LIMIT 100`);
      for (const c of cmds.rows) {
        const workflowId = c.payload.workflow_id as string;
        const ok = await start(client, workflowId, () => c.kind === 'payment_sync'
          ? client.workflow.start<typeof paymentSync>('paymentSync', { taskQueue: 'hub', workflowId, args: [c.original, backoff],
              workflowIdReusePolicy: WorkflowIdReusePolicy.REJECT_DUPLICATE })
          : client.workflow.start<typeof deliverWebhook>('deliverWebhook', { taskQueue: 'hub', workflowId, args: [c.original],
              workflowIdReusePolicy: WorkflowIdReusePolicy.REJECT_DUPLICATE }));
        if (ok) await pool.query('UPDATE commands SET started_at = now() WHERE id = $1', [c.id]);
      }
      if (inbox.rows.length === 500) again = true;
    } while (again);
  } catch (e) {
    console.error('drain failed', (e as Error).message);
  } finally {
    running = false;
  }
}

async function main() {
  const connection = await Connection.connect({ address: process.env.TEMPORAL_ADDRESS ?? 'temporal:7233' });
  const client = new Client({ connection });
  const listener = new PgClient({ connectionString: process.env.DATABASE_URL });
  await listener.connect();
  await listener.query('LISTEN inbox');
  await listener.query('LISTEN commands');
  listener.on('notification', () => void drain(client));
  setInterval(() => void drain(client), 5000);
  await drain(client);
  console.log('dispatcher listening');
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
