import React, { useMemo, useState } from "react";
import { Invoice } from "@app/billing/invoice";
import { formatAmount } from "../billing/invoice";

type Props = {
  invoices: Invoice[];
  onSelect?: (id: string) => void;
};

export function InvoiceList({ invoices, onSelect }: Props) {
  const [query, setQuery] = useState("");
  const shown = useMemo(() => invoices.filter((i) => i.title().includes(query)), [invoices, query]);
  return (
    <ul className="invoices" style={{ padding: 0 }}>
      {shown.map((invoice) => (
        <li key={invoice.id} onClick={() => onSelect?.(invoice.id)}>
          {invoice.title()} {formatAmount(invoice.total)}
        </li>
      ))}
      <input value={query} onChange={(e) => setQuery(e.target.value)} />
    </ul>
  );
}

export const EmptyState = ({ message }: { message: string }) => (
  <p className="empty">{message || "No invoices {yet}"}</p>
);

function useSelection(initial: string | null = null) {
  const [selected, setSelected] = useState(initial);
  return { selected, select: (id: string) => setSelected(id) };
}

export default InvoiceList;
