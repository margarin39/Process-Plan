// 受注(F1)の一覧・追加・編集・出荷済み・削除。
// 状態 open は計画の対象、closed は出荷済みなどで対象外(アプリ API の OrderStatus)。
import type { Order, OrderInput, OrderPatch, OrderStatus, Part } from "../api.js";
import { clear, cls, h } from "../dom.js";
import { ordersFromPaste, parseOrderForm } from "../forms.js";
import type { Screen, ScreenContext } from "../shell.js";
import { apiFieldErrors, errorMessage, field, localToday, openDialog, showFieldErrors, textInput } from "../ui.js";
import { openPasteDialog } from "./paste.js";

type StatusFilter = OrderStatus | "all";

export class OrdersScreen implements Screen {
  private orders: Order[] = [];
  private total = 0;
  private parts: Part[] = [];
  private status: StatusFilter = "open";
  private dueFrom = "";
  private dueTo = "";
  private readonly list: HTMLElement;

  constructor(
    private readonly ctx: ScreenContext,
    private readonly mount: HTMLElement,
  ) {
    this.list = h("div", { class: "list-wrap" });
  }

  async start(): Promise<void> {
    await Promise.all([this.reload(), this.reloadParts()]);
    this.render();
  }

  private async reloadParts(): Promise<void> {
    this.parts = (await this.ctx.api.listParts({ limit: 500 })).items;
  }

  private async reload(): Promise<void> {
    const page = await this.ctx.api.listOrders({
      status: this.status === "all" ? undefined : this.status,
      due_from: this.dueFrom || undefined,
      due_to: this.dueTo || undefined,
      limit: 500,
    });
    this.orders = page.items;
    this.total = page.total;
  }

  private async refresh(): Promise<void> {
    try {
      await this.reload();
    } catch (e) {
      this.ctx.toast.show(errorMessage(e), "error");
    }
    this.renderList();
  }

  private render(): void {
    clear(this.mount);
    const status = h(
      "select",
      { "aria-label": "状態" },
      h("option", { value: "open", selected: this.status === "open" }, "計画の対象(未出荷)"),
      h("option", { value: "closed", selected: this.status === "closed" }, "出荷済みなど(対象外)"),
      h("option", { value: "all", selected: this.status === "all" }, "すべて"),
    );
    status.addEventListener("change", () => {
      this.status = status.value as StatusFilter;
      void this.refresh();
    });
    const from = h("input", { type: "date", class: "date-input", value: this.dueFrom, "aria-label": "納期(から)" });
    const to = h("input", { type: "date", class: "date-input", value: this.dueTo, "aria-label": "納期(まで)" });
    const onDate = () => {
      this.dueFrom = from.value;
      this.dueTo = to.value;
      void this.refresh();
    };
    from.addEventListener("change", onDate);
    to.addEventListener("change", onDate);

    this.mount.append(
      h(
        "header",
        { class: "screen-head" },
        h("div", {}, h("h1", {}, "受注"), h("p", { class: "muted" }, "部品・数・納期を登録します。「計画の対象」の受注から計画を作ります。")),
        h(
          "div",
          { class: "actions" },
          h("button", { onclick: () => this.openPaste() }, "Excel から貼り付け"),
          h("button", { class: "primary", onclick: () => this.openForm(null) }, "＋ 受注を追加"),
        ),
      ),
      h("div", { class: "filters" }, status, h("label", { class: "field" }, "納期", from, "〜", to)),
      this.list,
    );
    this.renderList();
  }

  private renderList(): void {
    clear(this.list);
    if (this.parts.length === 0) {
      this.list.append(h("div", { class: "alert warn" }, "部品がまだありません。先に ", h("a", { href: "#/parts" }, "部品"), " を登録してください。"));
    }
    if (this.orders.length === 0) {
      this.list.append(h("p", { class: "empty" }, "当てはまる受注がありません。"));
      return;
    }
    const today = localToday();
    const table = h(
      "table",
      { class: "list data" },
      h(
        "thead",
        {},
        h(
          "tr",
          {},
          h("th", {}, "受注コード"),
          h("th", {}, "部品"),
          h("th", { class: "num" }, "数"),
          h("th", {}, "納期"),
          h("th", {}, "状態"),
          h("th", {}, "メモ"),
          h("th", {}, ""),
        ),
      ),
    );
    const tbody = h("tbody", {});
    for (const o of this.orders) {
      const overdue = o.status === "open" && o.due_date < today;
      tbody.append(
        h(
          "tr",
          { class: cls(o.status === "closed" && "inactive") },
          h("td", { class: "code" }, o.code),
          h("td", {}, h("span", { class: "code" }, o.part_code), " ", h("span", { class: "muted" }, o.part_name)),
          h("td", { class: "num" }, o.quantity.toLocaleString("ja-JP")),
          h("td", { class: cls(overdue && "late-text"), title: overdue ? "納期を過ぎています" : "" }, o.due_date),
          h("td", {}, o.status === "open" ? "対象" : h("span", { class: "tag" }, "出荷済みなど")),
          h("td", { class: "note-cell", title: o.note ?? "" }, o.note ?? ""),
          h(
            "td",
            { class: "row-actions" },
            h("button", { class: "small", onclick: () => this.openForm(o) }, "編集"),
            h(
              "button",
              { class: "small", onclick: () => void this.setStatus(o, o.status === "open" ? "closed" : "open") },
              o.status === "open" ? "出荷済みにする" : "対象に戻す",
            ),
            h("button", { class: "small", onclick: () => this.openDelete(o) }, "削除"),
          ),
        ),
      );
    }
    table.append(tbody);
    this.list.append(table);
    this.list.append(h("p", { class: "muted" }, this.total > this.orders.length ? `全 ${this.total} 件のうち ${this.orders.length} 件を表示しています。納期で絞り込んでください。` : `${this.total} 件`));
  }

  /** 部品を選ぶ欄(コードを打つと候補が出る)。値「コード 名前」からコードで部品を引く */
  private partPicker(current: Order | null): { input: HTMLInputElement; resolve: () => number | null; list: HTMLDataListElement } {
    const listId = `parts-${Math.random().toString(36).slice(2)}`;
    const list = h("datalist", { id: listId }, ...this.parts.map((p) => h("option", { value: `${p.code} ${p.name}` })));
    const input = textInput(current ? `${current.part_code} ${current.part_name}` : "", { list: listId, autocomplete: "off", placeholder: "部品コードを入れて選ぶ" });
    const resolve = () => {
      const code = input.value.trim().split(/\s+/)[0] ?? "";
      const p = this.parts.find((x) => x.code === code);
      if (p) return p.id;
      if (current && code === current.part_code) return current.part_id; // 無効にした部品のまま直すとき
      return null;
    };
    return { input, resolve, list };
  }

  private openForm(order: Order | null): void {
    const code = textInput(order?.code ?? "", { maxlength: "64", autocomplete: "off" });
    if (order) code.disabled = true; // 受注コードは変えられない(OrderPatch に code がない)
    const part = this.partPicker(order);
    const qty = textInput(order ? String(order.quantity) : "", { inputmode: "numeric", class: "num-input", autocomplete: "off" });
    const due = h("input", { type: "date", class: "date-input", value: order?.due_date ?? "" });
    const note = h("textarea", { rows: "2", maxlength: "2000" }, order?.note ?? "");
    const other = h("p", { class: "error-text" });
    const form = h(
      "div",
      { class: "dlg-body form" },
      field("受注コード", "code", code, order ? "受注コードは変えられません" : "半角の英数字と . _ -"),
      field("部品", "part_id", part.input),
      part.list,
      field("数(個)", "quantity", qty),
      field("納期", "due_date", due),
      field("メモ", "note", note),
      other,
    );
    const ok = h("button", { class: "primary" }, order ? "保存" : "追加");
    const cancel = h("button", {}, "やめる");
    const dlg = openDialog(order ? `受注 ${order.code} を直す` : "受注を追加する", form, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    (order ? part.input : code).focus();
    ok.addEventListener("click", async () => {
      const r = parseOrderForm({ code: code.value, partId: part.resolve(), quantity: qty.value, dueDate: due.value, note: note.value });
      if (!r.ok) {
        showFieldErrors(form, r.errors, other);
        return;
      }
      ok.disabled = true;
      try {
        if (order) await this.ctx.api.updateOrder(order.id, diffOrder(order, r.value));
        else await this.ctx.api.createOrder(r.value);
        dlg.close();
        this.ctx.toast.show(order ? `受注 ${order.code} を直しました` : `受注 ${r.value.code} を追加しました`);
        await this.refresh();
      } catch (e) {
        ok.disabled = false;
        const fe = apiFieldErrors(e);
        showFieldErrors(form, fe, other);
        if (Object.keys(fe).length === 0) other.textContent = errorMessage(e);
      }
    });
  }

  private async setStatus(o: Order, status: OrderStatus): Promise<void> {
    try {
      await this.ctx.api.updateOrder(o.id, { status });
      this.ctx.toast.show(status === "closed" ? `受注 ${o.code} を出荷済み(計画の対象外)にしました` : `受注 ${o.code} を計画の対象に戻しました`);
      await this.refresh();
    } catch (e) {
      this.ctx.toast.show(errorMessage(e), "error");
    }
  }

  private openDelete(o: Order): void {
    const body = h(
      "div",
      { class: "dlg-body" },
      h("p", {}, `受注 ${o.code}(${o.part_code} × ${o.quantity}、納期 ${o.due_date})を削除します。`),
      h("p", { class: "muted" }, "出荷が済んだ受注は、削除せず「出荷済みにする」を使うと記録に残ります。これまでの計画の記録は、削除しても残ります。"),
    );
    const ok = h("button", { class: "danger" }, "削除する");
    const cancel = h("button", {}, "やめる");
    const dlg = openDialog("受注を削除する", body, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      ok.disabled = true;
      try {
        await this.ctx.api.deleteOrder(o.id);
        dlg.close();
        this.ctx.toast.show(`受注 ${o.code} を削除しました`);
        await this.refresh();
      } catch (e) {
        dlg.close();
        this.ctx.toast.show(errorMessage(e), "error");
      }
    });
  }

  private openPaste(): void {
    const byCode = new Map(this.parts.map((p) => [p.code, p.id]));
    openPasteDialog<OrderInput>({
      title: "受注を Excel から貼り付ける",
      columns: "受注コード / 部品コード / 数 / 納期(2027/2/10 など) / メモ(任意)",
      example: "BO0028\tB0039\t9\t2027/2/10\nBO0054\tB0058\t7\t2027/2/12",
      parse: (text) => ordersFromPaste(text, byCode),
      create: (v) => this.ctx.api.createOrder(v),
      done: () => void this.refresh(),
    });
  }
}

/** 変えた項目だけを送る(OrderPatch は 1 項目以上) */
export function diffOrder(before: Order, after: OrderInput): OrderPatch {
  const patch: OrderPatch = {};
  if (after.part_id !== before.part_id) patch.part_id = after.part_id;
  if (after.quantity !== before.quantity) patch.quantity = after.quantity;
  if (after.due_date !== before.due_date) patch.due_date = after.due_date;
  if ((after.note ?? null) !== before.note) patch.note = after.note ?? null;
  if (Object.keys(patch).length === 0) patch.quantity = after.quantity; // 変更なしでも 422 にしない
  return patch;
}
