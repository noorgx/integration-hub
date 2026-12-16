import { NativeConnection, Worker } from '@temporalio/worker';
import * as activities from './activities';

async function main() {
  const connection = await NativeConnection.connect({ address: process.env.TEMPORAL_ADDRESS ?? 'temporal:7233' });
  const worker = await Worker.create({
    connection,
    taskQueue: 'hub',
    workflowsPath: require.resolve('./workflows'),
    activities,
    maxConcurrentActivityTaskExecutions: Number(process.env.MAX_ACTIVITIES ?? 200),
    maxConcurrentWorkflowTaskExecutions: 100,
    // Measured: with default pollers, workflow tasks waited 2-15 s in the queue at 6% worker CPU.
    // Autoscaling pollers follow the backlog; a large cache keeps workflows sticky to this worker.
    workflowTaskPollerBehavior: { type: 'autoscaling', minimum: 4, initial: 20, maximum: 100 },
    activityTaskPollerBehavior: { type: 'autoscaling', minimum: 4, initial: 20, maximum: 100 },
    maxCachedWorkflows: 5000,
  });
  console.log('worker started on task queue hub');
  await worker.run();
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
