import { useCallback, useEffect, useReducer } from "react";
import type { Money } from "@app/money";
import { add } from "../money";

type Action = { type: "add"; price: Money } | { type: "clear" };

interface CartState {
  total: Money;
  count: number;
  onChange?(state: CartState): void;
}

const initial: CartState = { total: { cents: 0 }, count: 0 };

function reducer(state: CartState, action: Action): CartState {
  switch (action.type) {
    case "add":
      return { ...state, total: add(state.total, action.price), count: state.count + 1 };
    case "clear":
      return initial;
  }
}

export function useCart(storageKey = "cart") {
  const [state, dispatch] = useReducer(reducer, initial);

  useEffect(() => {
    localStorage.setItem(storageKey, JSON.stringify(state));
  }, [storageKey, state]);

  const addItem = useCallback((price: Money) => dispatch({ type: "add", price }), []);
  return { state, addItem, clear: () => dispatch({ type: "clear" }) };
}

export const CartBadge = ({ count }: { count: number }): JSX.Element =>
  count > 0 ? <span className="badge">{count > 99 ? "99+" : count}</span> : <></>;

export default async function loadCart(id: string): Promise<CartState> {
  const res = await fetch(`/carts/${id}`);
  if (!res.ok) {
    throw new Error(`cart ${id}: ${res.status}`);
  }
  return (await res.json()) as CartState;
}
