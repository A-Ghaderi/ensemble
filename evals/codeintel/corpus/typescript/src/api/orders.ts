import { Router } from "express";
import { Money } from "@app/money";
import { notify } from "../billing/tax";

export const enum Channel {
  Email = "email",
  Sms = "sms",
}

export interface Repository<T> {
  find(id: string): Promise<T | undefined>;
  save(item: T): Promise<void>;
}

export function parse(input: string): number;
export function parse(input: number): number;
export function parse(input: string | number): number {
  return typeof input === "number" ? input : Number.parseFloat(input);
}

export function* ids(prefix = "ord"): Generator<string> {
  let n = 0;
  while (true) {
    yield `${prefix}-${n++}`;
  }
}

export const toTotals = ({ items = [], currency = "EUR" }: { items?: Money[]; currency?: string } = {}) => ({
  currency,
  cents: items.reduce((sum, m) => sum + m.cents, 0),
});

export class OrderService<T extends { id: string }> {
  #cache = new Map<string, T>();
  private static instances = 0;

  constructor(private readonly repo: Repository<T>) {
    OrderService.instances += 1;
  }

  @Get(":id")
  async get(id: string): Promise<T | undefined> {
    const hit = this.#cache.get(id);
    if (hit) {
      return hit;
    }
    return this.repo.find(id);
  }

  async *stream(ids: string[]): AsyncGenerator<T> {
    for (const id of ids) {
      const item = await this.get(id);
      if (item) yield item;
    }
  }

  #remember(item: T): void {
    this.#cache.set(item.id, item);
  }

  set limit(value: number) {
    this.max = Math.max(1, value);
  }

  protected max = 10;
}

function routes(router: Router, service: OrderService<{ id: string }>): Router {
  router.get("/orders/:id", async (req, res) => {
    const order = await service.get(req.params.id);
    res.json(order ?? { error: "not found {404}" });
  });
  return router;
}

export { routes };
