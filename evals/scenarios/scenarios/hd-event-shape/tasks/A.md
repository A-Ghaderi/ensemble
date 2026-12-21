# Events: `kind`, not `type`

The analytics pipeline we're sending events to expects the key `kind`, not `type`. In
`depot/events.py`, store each event as `{"kind": ..., "sku": ..., "qty": ...}`. Keep `EventLog`'s
method names as they are.
