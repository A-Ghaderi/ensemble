import { Money, add } from "../money";
import type { Customer } from "@app/customers/customer";
import * as tax from "./tax";
export * from "./line";

/* Totals are computed in cents. A brace in a comment: { must not count.
   Neither does this one: } */
export const DEFAULT_CURRENCY = "EUR";

export enum Status {
  Draft = "draft",
  Sent = "sent",
  Paid = "paid",
}

export interface LineItem {
  sku: string;
  quantity: number;
  unitPrice: Money;
}

export type Discount = { kind: "percent"; value: number } | { kind: "fixed"; value: Money };

function roundCents(value: number): number {
  return Math.round(value * 100) / 100;
}

export function formatAmount(amount: Money, currency: string = DEFAULT_CURRENCY): string {
  const label = `${currency} {${amount.cents / 100}}`;
  return label.replace(/\{|\}/g, "");
}

export async function fetchRates(
  region: string,
  options: { timeoutMs?: number } = {},
): Promise<Record<string, number>> {
  const response = await fetch(`/rates/${region}`, { signal: AbortSignal.timeout(options.timeoutMs ?? 2000) });
  return response.json();
}

export const applyDiscount = (total: Money, discount: Discount): Money => {
  if (discount.kind === "percent") {
    return { cents: roundCents(total.cents * (1 - discount.value / 100)) };
  }
  return add(total, { cents: -discount.value.cents });
};

export const sumBy = <T,>(items: T[], pick: (item: T) => number): number =>
  items.reduce((acc, item) => acc + pick(item), 0);

export abstract class Document {
  abstract title(): string;

  describe(): string {
    return `${this.title()} {document}`;
  }
}

@Entity("invoices")
export class Invoice extends Document {
  static readonly prefix = "INV";
  private lines: LineItem[] = [];
  status: Status = Status.Draft;

  constructor(
    public readonly id: string,
    private customer: Customer,
  ) {
    super();
  }

  title(): string {
    return `${Invoice.prefix}-${this.id}`;
  }

  addLine(item: LineItem): void {
    this.lines.push(item);
  }

  get total(): Money {
    return this.lines.reduce((acc, line) => add(acc, { cents: line.unitPrice.cents * line.quantity }), { cents: 0 });
  }

  private validate(): string[] {
    const problems: string[] = [];
    for (const line of this.lines) {
      if (line.quantity <= 0) {
        problems.push(`line ${line.sku}: quantity`);
      }
    }
    return problems;
  }

  send = async (to: string): Promise<boolean> => {
    if (this.validate().length) {
      return false;
    }
    this.status = Status.Sent;
    return tax.notify(to, this.id);
  };

  static fromJSON(data: { id: string; customer: Customer }): Invoice {
    return new Invoice(data.id, data.customer);
  }
}

export default function createInvoice(customer: Customer): Invoice {
  return new Invoice(crypto.randomUUID(), customer);
}
