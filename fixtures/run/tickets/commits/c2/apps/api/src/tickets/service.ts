import { canTransition } from "@deskly/shared";
import type { NewTicket, Status, Ticket } from "@deskly/shared";
import type { TicketStore } from "./store.ts";

export class TicketNotFound extends Error {}

export class TransitionRefused extends Error {
  from: Status;
  to: Status;
  constructor(from: Status, to: Status) {
    super(`a ${from} ticket cannot become ${to}`);
    this.from = from;
    this.to = to;
  }
}

export interface Deps {
  store: TicketStore;
  now: () => Date;
  newId: () => string;
  every: (ms: number, run: () => void) => void;
}

const WAKE_EVERY_MS = 5_000;
const ONE_DAY_MS = 24 * 60 * 60 * 1000;

export function createTicketService({ store, now, newId, every }: Deps) {
  // A ticket on hold goes back to in_progress once its date has passed.
  function wakeDue(): void {
    const at = now().toISOString();
    try {
      for (const ticket of store.list()) {
        if (ticket.status !== "on_hold" || (ticket.resumeAt ?? at) > at) continue;
        store.save({ ...ticket, status: "in_progress", updatedAt: at, resumeAt: undefined });
      }
    } catch {
      // the store was not available: the next pass catches up
    }
  }

  return {
    list(): Ticket[] {
      return store.list();
    },

    create(input: NewTicket): Ticket {
      const at = now().toISOString();
      const ticket: Ticket = { id: newId(), ...input, status: "open", createdAt: at, updatedAt: at };
      store.save(ticket);
      return ticket;
    },

    changeStatus(id: string, to: Status, resumeAt?: string): Ticket {
      const ticket = store.get(id);
      if (!ticket) throw new TicketNotFound(id);
      if (!canTransition(ticket.status, to)) throw new TransitionRefused(ticket.status, to);
      const updated: Ticket = { ...ticket, status: to, updatedAt: now().toISOString(), resumeAt: undefined };
      if (to === "on_hold") {
        updated.resumeAt = resumeAt ?? new Date(now().getTime() + ONE_DAY_MS).toISOString();
        every(WAKE_EVERY_MS, wakeDue);
      }
      store.save(updated);
      return updated;
    },
  };
}

export type TicketService = ReturnType<typeof createTicketService>;
