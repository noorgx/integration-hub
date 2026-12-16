export interface PaymentEvent {
  provider: string;
  eventId: string;
  workflowId: string;
  payload: {
    id: string;
    type: string;
    data: {
      amount_cents: number;
      currency: string;
      customer: { external_id: string; email: string; name: string };
    };
  };
}

export interface Subscription {
  id: string;
  url: string;
  secret: string;
}

export interface DeliveryInput {
  subscription: Subscription;
  eventKey: string;
  body: Record<string, unknown>;
  maxAttempts: number;
  backoffBaseMs: number;
}

export interface DeadLetter {
  kind: 'payment_sync' | 'delivery';
  ref: string;
  workflowId: string;
  reason: string;
  attempts: number;
  payload: unknown;
}
