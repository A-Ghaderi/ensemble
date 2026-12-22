"""Hand labels for the code-intelligence eval: what a correct answer is for each corpus file.

Policy, the same for every language:

* **Definitions**: functions, methods (constructors too), classes and their kin (interfaces, enums,
  records, structs, type aliases, Go function types and interface methods), and top-level named
  constants. Fields and local variables are not definitions.
* **Probes**: an edit on the line containing the text touches this innermost definition (``None``: no
  definition, such as an import). This is what collision detection uses.
* **Headers**: the definition's header line, whitespace collapsed, ``(`` and ``)`` without padding or a
  trailing comma, no body.
* **Public**: reachable from another file. Python: no leading underscore. TypeScript: exported
  top-level definitions and their members not marked ``private``. Java: not ``private``
  (package-private members are called by the package's other files). Go: every top-level name and
  method (lowercase ones are used by the package's other files). Anything nested inside a function or
  method is never public, and neither are constants: interface changes compare headers, and a
  constant's value is not a signature.
* **Imports**: the repo files the file depends on, including same-package files it uses without an
  import (Go, Java), and never a standard-library or third-party package.
* **Edits**: a change to the file and the interface changes it must report, as ``(symbol, kind)``.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Edit:
    what: str
    old: str
    new: str
    expect: set[tuple[str, str]]


@dataclass
class FileLabels:
    language: str
    root: str  # corpus folder
    path: str  # repo-relative
    defs: set[str]
    probes: list[tuple[str, str | None]]
    headers: dict[str, str]
    public: set[str]
    imports: set[str]
    edits: list[Edit] = field(default_factory=list)


PYTHON = FileLabels(
    "python",
    "python",
    "shop/billing/invoice.py",
    defs={
        "DEFAULT_CURRENCY", "Status", "LineItem", "_round_cents", "format_amount", "fetch_rates", "Invoice",
        "Invoice.__init__", "Invoice.title", "Invoice.add_line", "Invoice.total", "Invoice._validate",
        "Invoice.send", "Invoice.from_json", "Invoice.Builder", "Invoice.Builder.build",
    },
    probes=[
        ("from ..money import", None),
        ('return label.replace("{"', "format_amount"),
        ("timeout: float = 2.0,", "fetch_rates"),
        ('prefix = "INV"', "Invoice"),
        ("self.lines.append(item)", "Invoice.add_line"),
        ("total = add(total", "Invoice.total"),
        ('problems.append(f"line', "Invoice._validate"),
        ("return await tax.notify", "Invoice.send"),
        ('return Invoice("", Customer', "Invoice.Builder.build"),
    ],
    headers={
        "format_amount": "def format_amount(amount: Money, currency: str = DEFAULT_CURRENCY) -> str",
        "fetch_rates": "async def fetch_rates(region: str, timeout: float = 2.0) -> dict[str, float]",
        "Invoice.add_line": "def add_line(self, item: LineItem) -> None",
        "Invoice": "class Invoice",
    },
    public={
        "Status", "LineItem", "format_amount", "fetch_rates", "Invoice", "Invoice.__init__",
        "Invoice.title", "Invoice.add_line", "Invoice.total", "Invoice.send", "Invoice.from_json",
        "Invoice.Builder", "Invoice.Builder.build",
    },
    imports={"shop/customers/customer.py", "shop/money.py", "shop/billing/tax.py", "shop/billing/__init__.py"},
    edits=[
        Edit("public signature", "def format_amount(amount: Money, currency: str = DEFAULT_CURRENCY) -> str:",
             "def format_amount(amount: Money, currency: str, symbol: bool = False) -> str:",
             {("format_amount", "changed")}),
        Edit("private signature", "def _round_cents(value: float) -> float:",
             "def _round_cents(value: float, places: int = 2) -> float:", set()),
        Edit("body only", "return round(value * 100) / 100", "return round(value, 2)", set()),
        Edit("removed method", "    def add_line(self, item: LineItem) -> None:\n        self.lines.append(item)\n\n",
             "", {("Invoice.add_line", "removed")}),
        Edit("private method", "    def _validate(self) -> list[str]:", "    def _validate(self, strict: bool) -> list[str]:",
             set()),
    ],
)  # fmt: skip

TYPESCRIPT = FileLabels(
    "typescript",
    "typescript",
    "src/billing/invoice.ts",
    defs={
        "DEFAULT_CURRENCY", "Status", "LineItem", "Discount", "roundCents", "formatAmount", "fetchRates",
        "applyDiscount", "sumBy", "Document", "Document.title", "Document.describe", "Invoice",
        "Invoice.constructor", "Invoice.title", "Invoice.addLine", "Invoice.total", "Invoice.validate",
        "Invoice.send", "Invoice.fromJSON", "createInvoice",
    },
    probes=[
        ('import * as tax from "./tax";', None),
        ("Sent = \"sent\",", "Status"),
        ("unitPrice: Money;", "LineItem"),
        ('return label.replace(/\\{|\\}/g, "");', "formatAmount"),
        ("return response.json();", "fetchRates"),
        ("return add(total, { cents: -discount.value.cents });", "applyDiscount"),
        ("items.reduce((acc, item) => acc + pick(item), 0);", "sumBy"),
        ("return `${this.title()} {document}`;", "Document.describe"),
        ("private lines: LineItem[] = [];", "Invoice"),
        ("super();", "Invoice.constructor"),
        ("this.lines.push(item);", "Invoice.addLine"),
        ("problems.push(`line ${line.sku}: quantity`);", "Invoice.validate"),
        ("this.status = Status.Sent;", "Invoice.send"),
        ("return new Invoice(data.id, data.customer);", "Invoice.fromJSON"),
        ("return new Invoice(crypto.randomUUID(), customer);", "createInvoice"),
    ],
    headers={
        "formatAmount": "export function formatAmount(amount: Money, currency: string = DEFAULT_CURRENCY): string",
        "fetchRates": "export async function fetchRates(region: string, options: { timeoutMs?: number } = {}): "
        "Promise<Record<string, number>>",
        "applyDiscount": "export const applyDiscount = (total: Money, discount: Discount): Money =>",
        "Invoice.addLine": "addLine(item: LineItem): void",
        "Invoice": "export class Invoice extends Document",
    },
    public={
        "Status", "LineItem", "Discount", "formatAmount", "fetchRates", "applyDiscount", "sumBy",
        "Document", "Document.title", "Document.describe", "Invoice", "Invoice.constructor", "Invoice.title",
        "Invoice.addLine", "Invoice.total", "Invoice.send", "Invoice.fromJSON", "createInvoice",
    },
    imports={"src/money.ts", "src/customers/customer.ts", "src/billing/tax.ts", "src/billing/line.ts"},
    edits=[
        Edit("public signature", "export function formatAmount(amount: Money, currency: string = DEFAULT_CURRENCY): string {",
             "export function formatAmount(amount: Money, currency: string, symbol = false): string {",
             {("formatAmount", "changed")}),
        Edit("private signature", "function roundCents(value: number): number {",
             "function roundCents(value: number, places = 2): number {", set()),
        Edit("body only", "return Math.round(value * 100) / 100;", "return Number(value.toFixed(2));", set()),
        Edit("removed method", "  addLine(item: LineItem): void {\n    this.lines.push(item);\n  }\n\n", "",
             {("Invoice.addLine", "removed")}),
        Edit("private method", "  private validate(): string[] {", "  private validate(strict = false): string[] {",
             set()),
    ],
)  # fmt: skip

TSX = FileLabels(
    "typescript",
    "typescript",
    "src/components/InvoiceList.tsx",
    defs={"Props", "InvoiceList", "EmptyState", "useSelection"},
    probes=[
        ("onSelect?: (id: string) => void;", "Props"),
        ("{invoice.title()} {formatAmount(invoice.total)}", "InvoiceList"),
        ('<input value={query}', "InvoiceList"),
        ('<p className="empty">', "EmptyState"),
        ("const [selected, setSelected] = useState(initial);", "useSelection"),
        ("export default InvoiceList;", None),
    ],
    headers={
        "InvoiceList": "export function InvoiceList({ invoices, onSelect }: Props)",
        "EmptyState": "export const EmptyState = ({ message }: { message: string }) =>",
    },
    public={"InvoiceList", "EmptyState"},
    imports={"src/billing/invoice.ts"},
)

GO = FileLabels(
    "go",
    "go",
    "billing/invoice.go",
    defs={
        "DefaultCurrency", "StatusDraft", "StatusSent", "ErrEmpty", "Status", "Line", "Invoice", "Notifier",
        "Notifier.Notify", "Notifier.Close", "HandlerFunc", "New", "Invoice.AddLine", "Invoice.Total",
        "Invoice.validate", "Invoice.Send", "Format", "Map", "List", "List.Push", "Handler", "init",
    },
    probes=[
        ('"net/http"', None),
        ("Quantity int", "Line"),
        ("Close() error", "Notifier.Close"),
        ("inv.Lines = append(inv.Lines, l)", "Invoice.AddLine"),
        ("total = total.Add(", "Invoice.Total"),
        ('problems = append(problems, fmt.Sprintf("line %s', "Invoice.validate"),
        ("inv.Status = StatusSent", "Invoice.Send"),
        ("return r.Replace(template)", "Format"),
        ("out = append(out, f(x))", "Map"),
        ("l.items = append(l.items, v)", "List.Push"),
        ('fmt.Fprintf(w, "{\\"total\\": %d}"', "Handler"),
        ("_ = DefaultCurrency", "init"),
    ],
    headers={
        "Invoice.Send": "func (inv *Invoice) Send(ctx context.Context, n Notifier, to string) error",
        "Map": "func Map[T any, U any](xs []T, f func(T) U) []U",
        "Invoice.Total": "func (inv Invoice) Total() Money",
        "Notifier.Notify": "Notify(ctx context.Context, to string, id string) error",
        "Invoice": "type Invoice struct",
    },
    public={
        "Status", "Line", "Invoice", "Notifier", "Notifier.Notify", "Notifier.Close", "HandlerFunc", "New", "Invoice.AddLine", "Invoice.Total",
        "Invoice.validate", "Invoice.Send", "Format", "Map", "List", "List.Push", "Handler", "init",
    },
    imports={"internal/store/store.go", "billing/money.go"},
    edits=[
        Edit("public signature", "func Format(m Money, currency string) string {",
             "func Format(m Money, currency string, symbol bool) string {", {("Format", "changed")}),
        Edit("interface method", "Close() error", "Close(ctx context.Context) error", {("Notifier.Close", "changed")}),
        Edit("body only", "inv.Status = StatusSent", "inv.Status = Status(StatusSent)", set()),
        Edit("removed method", "func (inv *Invoice) AddLine(l Line) {\n\tinv.Lines = append(inv.Lines, l)\n}\n\n", "",
             {("Invoice.AddLine", "removed")}),
    ],
)  # fmt: skip

JAVA = FileLabels(
    "java",
    "java",
    "src/main/java/com/acme/shop/billing/Invoice.java",
    defs={
        "Invoice", "Invoice.Status", "Invoice.Status.isOpen", "Invoice.Line", "Invoice.Line.Line",
        "Invoice.Line.total", "Invoice.Notifier", "Invoice.Notifier.notify", "Invoice.Notifier.channel",
        "Invoice.Invoice", "Invoice.addLine", "Invoice.total", "Invoice.validate", "Invoice.describe",
        "Invoice.send", "Invoice.sorted", "Invoice.compareTo", "Invoice.reminder", "Invoice.reminder.run",
        "Invoice.Builder", "Invoice.Builder.id", "Invoice.Builder.build",
    },
    probes=[
        ("import java.util.List;", None),
        ("private final Customer customer;", "Invoice"),
        ("return this != PAID;", "Invoice.Status.isOpen"),
        ('throw new IllegalArgumentException("quantity {"', "Invoice.Line.Line"),
        ("return price.times(quantity);", "Invoice.Line.total"),
        ('return "email";', "Invoice.Notifier.channel"),
        ("this.customer = customer;", "Invoice.Invoice"),
        ("this(id, Customer.anonymous());", "Invoice.Invoice"),
        ("lines.add(line);", "Invoice.addLine"),
        ("sum = sum.plus(line.total());", "Invoice.total"),
        ("problems.add(\"line \" + line.sku()", "Invoice.validate"),
        ("return template.formatted(pad(id, 8));", "Invoice.describe"),
        ("status = Status.SENT;", "Invoice.send"),
        ("copy.sort(null);", "Invoice.sorted"),
        ("return id.compareTo(other.id);", "Invoice.compareTo"),
        ("System.out.println(PREFIX + id);", "Invoice.reminder.run"),
        ("return this;", "Invoice.Builder.id"),
        ("return new Invoice(id);", "Invoice.Builder.build"),
    ],
    headers={
        "Invoice.send": "public boolean send(Notifier notifier, String to) throws java.io.IOException",
        "Invoice.sorted": "public static <T extends Comparable<T>> List<T> sorted(List<T> items)",
        "Invoice.addLine": "public void addLine(Line line)",
        "Invoice.describe": "String describe()",
        "Invoice.Notifier.notify": "boolean notify(String to, String id) throws java.io.IOException",
        "Invoice": "public class Invoice extends Document implements Comparable<Invoice>",
    },
    public={
        "Invoice", "Invoice.Status", "Invoice.Status.isOpen", "Invoice.Line", "Invoice.Line.Line",
        "Invoice.Line.total", "Invoice.Notifier", "Invoice.Notifier.notify", "Invoice.Notifier.channel",
        "Invoice.Invoice", "Invoice.addLine", "Invoice.total", "Invoice.describe", "Invoice.send", "Invoice.sorted",
        "Invoice.compareTo", "Invoice.reminder", "Invoice.Builder", "Invoice.Builder.id", "Invoice.Builder.build",
    },
    imports={
        "src/main/java/com/acme/shop/customers/Customer.java",
        "src/main/java/com/acme/shop/util/Strings.java",
        "src/main/java/com/acme/shop/billing/Money.java",
        "src/main/java/com/acme/shop/billing/Document.java",
    },
    edits=[
        Edit("public signature", "    public void addLine(Line line) {", "    public void addLine(Line line, int index) {",
             {("Invoice.addLine", "changed")}),
        Edit("private signature", "    private List<String> validate() {", "    private List<String> validate(boolean strict) {",
             set()),
        Edit("body only", "status = Status.SENT;", "this.status = Status.SENT;", set()),
        Edit("interface method", "        boolean notify(String to, String id) throws java.io.IOException;",
             "        boolean notify(String to, String id, int retries) throws java.io.IOException;",
             {("Invoice.Notifier.notify", "changed")}),
        Edit("package-private method", "    String describe() {", "    String describe(boolean full) {",
             {("Invoice.describe", "changed")}),
    ],
)  # fmt: skip

ALL = [PYTHON, TYPESCRIPT, TSX, GO, JAVA]


# ---- held out: written and labelled after the readers were tuned on the files above, never tuned on

HELD_OUT_TS = FileLabels(
    "typescript",
    "typescript",
    "src/api/orders.ts",
    defs={
        "Channel", "Repository", "Repository.find", "Repository.save", "parse", "ids", "toTotals", "OrderService",
        "OrderService.constructor", "OrderService.get", "OrderService.stream", "OrderService.#remember",
        "OrderService.limit", "routes",
    },
    probes=[
        ('return typeof input === "number"', "parse"),
        ("yield `${prefix}-${n++}`;", "ids"),
        ("cents: items.reduce((sum, m) => sum + m.cents, 0),", "toTotals"),
        ("OrderService.instances += 1;", "OrderService.constructor"),
        ("return this.repo.find(id);", "OrderService.get"),
        ("if (item) yield item;", "OrderService.stream"),
        ("this.#cache.set(item.id, item);", "OrderService.#remember"),
        ("this.max = Math.max(1, value);", "OrderService.limit"),
        ("protected max = 10;", "OrderService"),
        ('res.json(order ?? { error: "not found {404}" });', "routes"),
        ("export { routes };", None),
        ("save(item: T): Promise<void>;", "Repository.save"),
    ],
    headers={
        "toTotals": 'export const toTotals = ({ items = [], currency = "EUR" }: { items?: Money[]; currency?: string } '
        "= {}) =>",
        "OrderService.get": "async get(id: string): Promise<T | undefined>",
        "OrderService.stream": "async *stream(ids: string[]): AsyncGenerator<T>",
        "ids": 'export function* ids(prefix = "ord"): Generator<string>',
        "OrderService": "export class OrderService<T extends { id: string }>",
    },
    public={
        "Channel", "Repository", "Repository.find", "Repository.save", "parse", "ids", "toTotals", "OrderService",
        "OrderService.constructor", "OrderService.get", "OrderService.stream", "OrderService.limit", "routes",
    },
    imports={"src/money.ts", "src/billing/tax.ts"},
    edits=[
        Edit("public signature", "  async get(id: string): Promise<T | undefined> {",
             "  async get(id: string, fresh = false): Promise<T | undefined> {", {("OrderService.get", "changed")}),
        Edit("private method", "  #remember(item: T): void {", "  #remember(item: T, ttl = 0): void {", set()),
        Edit("removed function",
             'export function* ids(prefix = "ord"): Generator<string> {\n  let n = 0;\n  while (true) {\n'
             "    yield `${prefix}-${n++}`;\n  }\n}\n\n", "", {("ids", "removed")}),
    ],
)  # fmt: skip

HELD_OUT_GO = FileLabels(
    "go",
    "go",
    "cache/cache.go",
    defs={
        "Number", "Store", "Store.Get", "Reader", "Reader.Keys", "mu", "entries", "hook", "entry", "Cache",
        "Cache.Reset", "Split", "Sum", "Cache.Put",
    },
    probes=[
        ("~int | ~int64 | ~float64", "Number"),
        ("Keys() []string", "Reader.Keys"),
        ("defer mu.Unlock()", "Cache.Reset"),
        ("return s[:i], s[i+1:], nil", "Split"),
        ("total += x", "Sum"),
        ("hook(key)", "Cache.Put"),
        ("_ = key", "hook"),
        ("expires time.Time", "entry"),
        ('"sync"', None),
    ],
    headers={
        "Split": "func Split(s string) (head, tail string, err error)",
        "Cache.Reset": "func (*Cache) Reset()",
        "Sum": "func Sum[T Number](xs ...T) T",
        "Store.Get": "Get(key string) (billing.Money, bool)",
    },
    public={
        "Number", "Store", "Store.Get", "Reader", "Reader.Keys", "entry", "Cache", "Cache.Reset", "Split", "Sum",
        "Cache.Put",
    },
    imports={"billing/invoice.go", "billing/money.go", "billing/rates.go"},
    edits=[
        Edit("public signature", "func Split(s string) (head, tail string, err error) {",
             "func Split(s string, sep rune) (head, tail string, err error) {", {("Split", "changed")}),
        Edit("interface method", "Keys() []string", "Keys(prefix string) []string", {("Reader.Keys", "changed")}),
    ],
)  # fmt: skip

HELD_OUT_JAVA = FileLabels(
    "java",
    "java",
    "src/main/java/com/acme/shop/orders/OrderRepo.java",
    defs={
        "Shape", "OrderRepo", "OrderRepo.Op", "OrderRepo.Op.apply", "OrderRepo.Listener", "OrderRepo.Listener.none",
        "OrderRepo.Listener.changed", "OrderRepo.totals", "OrderRepo.values", "OrderRepo.price", "OrderRepo.label",
        "OrderRepo.each", "OrderRepo.Cursor", "OrderRepo.Cursor.next",
    },
    probes=[
        ("COUNTS = new java.util.HashMap<>();", "OrderRepo"),
        ("return a + b;", "OrderRepo.Op.apply"),
        ("return item -> { };", "OrderRepo.Listener.none"),
        ("out.computeIfAbsent(key", "OrderRepo.totals"),
        ("return new int[] {1, 2, 3};", "OrderRepo.values"),
        ('yield "one";', "OrderRepo.label"),
        ("System.out.println(item);", "OrderRepo.each"),
        ("position++;", "OrderRepo.Cursor.next"),
        ("int position;", "OrderRepo.Cursor"),
        ("import java.util.Map;", None),
    ],
    headers={
        "OrderRepo.totals": "public Map<String, List<Integer>> totals(String... keys)",
        "OrderRepo.values": "int[] values()",
        "OrderRepo.price": "protected abstract Money price(T item)",
        "OrderRepo": "public abstract class OrderRepo<T extends Comparable<T>, ID> extends Base<T>",
        "OrderRepo.Listener.changed": "void changed(Object item)",
    },
    public={
        "Shape", "OrderRepo", "OrderRepo.Op", "OrderRepo.Op.apply", "OrderRepo.Listener", "OrderRepo.Listener.none",
        "OrderRepo.Listener.changed", "OrderRepo.totals", "OrderRepo.values", "OrderRepo.price", "OrderRepo.label",
        "OrderRepo.Cursor", "OrderRepo.Cursor.next",
    },
    imports={"src/main/java/com/acme/shop/billing/Money.java"},
    edits=[
        Edit("public signature", "    int[] values() {", "    int[] values(int n) {", {("OrderRepo.values", "changed")}),
        Edit("private method", "    private void each(List<T> items) {",
             "    private void each(List<T> items, boolean log) {", set()),
        Edit("abstract method", "    protected abstract Money price(T item);",
             "    protected abstract Money price(T item, int qty);", {("OrderRepo.price", "changed")}),
    ],
)  # fmt: skip

HELD_OUT = [HELD_OUT_TS, HELD_OUT_GO, HELD_OUT_JAVA]


# ---- held out, second round: written after the first held-out TypeScript file was spent on fixes

HELD_OUT_JS = FileLabels(
    "typescript",
    "typescript",
    "src/legacy/util.js",
    defs={"RETRIES", "Queue", "Queue.prototype.push", "slug", "join", "Timer", "Timer.start", "Timer.elapsed"},
    probes=[
        ("this.limit = limit || RETRIES;", "Queue"),
        ('throw new Error("queue full {"', "Queue.prototype.push"),
        ('return text.toLowerCase().replace(/[^a-z0-9]+/g, "-");', "slug"),
        ("this.at = Date.now();", "Timer.start"),
        ("return Date.now() - t.at;", "Timer.elapsed"),
        ('const path = require("path");', None),
    ],
    headers={"Timer.elapsed": "static elapsed(t)", "Queue": "function Queue(limit)"},
    public={"Queue", "Queue.prototype.push", "slug", "join", "Timer", "Timer.start", "Timer.elapsed"},
    imports={"src/money.ts"},
)

HELD_OUT_HOOKS = FileLabels(
    "typescript",
    "typescript",
    "src/hooks/useCart.tsx",
    defs={"Action", "CartState", "CartState.onChange", "reducer", "useCart", "CartBadge", "loadCart"},
    probes=[
        ("return { ...state, total: add(state.total, action.price), count: state.count + 1 };", "reducer"),
        ("localStorage.setItem(storageKey, JSON.stringify(state));", "useCart"),
        ('return { state, addItem, clear: () => dispatch({ type: "clear" }) };', "useCart"),
        ('count > 0 ? <span className="badge">', "CartBadge"),
        ("throw new Error(`cart ${id}: ${res.status}`);", "loadCart"),
        ("count: number;", "CartState"),
        ("const initial: CartState", None),
    ],
    headers={
        "useCart": 'export function useCart(storageKey = "cart")',
        "loadCart": "export default async function loadCart(id: string): Promise<CartState>",
        "CartBadge": "export const CartBadge = ({ count }: { count: number }): JSX.Element =>",
    },
    public={"useCart", "CartBadge", "loadCart"},
    imports={"src/money.ts"},
    edits=[
        Edit("public signature", 'export function useCart(storageKey = "cart") {',
             'export function useCart(storageKey = "cart", persist = true) {', {("useCart", "changed")}),
        Edit("private function", "function reducer(state: CartState, action: Action): CartState {",
             "function reducer(state: CartState, action: Action, now = 0): CartState {", set()),
    ],
)  # fmt: skip

HELD_OUT_2 = [HELD_OUT_JS, HELD_OUT_HOOKS]
