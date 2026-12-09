// 計画を作る(F2)。期間と対象の受注を選び、POST /plans で作る。作った計画はカレンダーで開く。
// 組み合わせと割り付けはエンジンが行う。この画面は入力と、作る前の確認(稼働日、条件、受注)だけ。
import type { CalendarDay, Order, PlanSummary, PlantSettings, Pricing } from "../api.js";
import { addDays } from "../dates.js";
import { append, clear, cls, h } from "../dom.js";
import { kg, pct } from "../format.js";
import { MAX_PERIOD_DAYS, parsePlanForm } from "../forms.js";
import type { Screen, ScreenContext } from "../shell.js";
import { apiFieldErrors, dateTimeLabel, errorMessage, field, localToday, showFieldErrors } from "../ui.js";

/** 一度に計画へ入れられる受注の上限(エンジン契約の受注 500 行) */
const MAX_ORDERS = 500;

export class NewPlanScreen implements Screen {
  private plant: PlantSettings | null = null;
  private pricing: Pricing | null = null;
  private orders: Order[] = [];
  private ordersTotal = 0;
  private plans: PlanSummary[] = [];
  private selected = new Set<number>();
  private allOpen = true;
  private from = "";
  private to = "";
  private calendarSeq = 0;

  private readonly daysInfo = h("div", { class: "days-info", "aria-live": "polite" });
  private readonly orderBox = h("div", {});

  constructor(
    private readonly ctx: ScreenContext,
    private readonly mount: HTMLElement,
  ) {}

  async start(): Promise<void> {
    const [plant, pricing, orders, plans] = await Promise.all([
      this.ctx.api.getPlantSettings(),
      this.ctx.api.getPricing(),
      this.ctx.api.listOrders({ status: "open", limit: 500 }),
      this.ctx.api.listPlans(10, 0),
    ]);
    this.plant = plant;
    this.pricing = pricing.current;
    this.orders = orders.items;
    this.ordersTotal = orders.total;
    this.plans = plans.items;
    this.from = addDays(localToday(), 1);
    this.to = addDays(this.from, 27);
    this.render();
    void this.loadDays();
  }

  private render(): void {
    clear(this.mount);
    const from = h("input", { type: "date", class: "date-input", value: this.from });
    const to = h("input", { type: "date", class: "date-input", value: this.to });
    const onDate = () => {
      this.from = from.value;
      this.to = to.value;
      void this.loadDays();
      this.renderOrders();
    };
    from.addEventListener("change", onDate);
    to.addEventListener("change", onDate);
    const note = h("textarea", { rows: "2", maxlength: "2000", placeholder: "例: 2月分の計画(任意)" });
    const other = h("p", { class: "error-text" });
    const create = h("button", { class: "primary big" }, "計画を作る");
    const progress = h("p", { class: "muted", "aria-live": "polite" });

    const form = h(
      "div",
      { class: "plan-form" },
      h(
        "section",
        { class: "card form" },
        h("h2", {}, "1. 期間"),
        h(
          "div",
          { class: "row" },
          field("湯入れを置き始める日", "period_from", from),
          field("最後の日", "period_to", to, `最長 ${MAX_PERIOD_DAYS} 日`),
        ),
        this.daysInfo,
      ),
      this.renderConditions(),
      h("section", { class: "card form" }, h("h2", {}, "3. 対象の受注"), this.orderBox),
      h(
        "section",
        { class: "card form" },
        h("h2", {}, "4. 作る"),
        field("メモ", "note", note),
        other,
        h("div", { class: "form-actions start" }, create, progress),
        h("p", { class: "muted" }, "作った計画は下書きです。カレンダーで確かめて手直しし、「確定する」で採用します。今ある計画は変わりません。"),
      ),
    );
    create.addEventListener("click", async () => {
      const r = parsePlanForm({ periodFrom: from.value, periodTo: to.value, allOpen: this.allOpen, selectedIds: [...this.selected], note: note.value });
      if (!r.ok) {
        showFieldErrors(form, r.errors, other);
        if (r.errors.order_ids) other.textContent = r.errors.order_ids;
        return;
      }
      showFieldErrors(form, {}, other);
      create.disabled = true;
      progress.textContent = "計画を作っています… 受注が多いと 1 分ほどかかります。このままお待ちください。";
      try {
        const plan = await this.ctx.api.createPlan(r.value);
        this.ctx.toast.show(`計画 #${plan.id} を作りました`);
        this.ctx.go("calendar", plan.id);
      } catch (e) {
        create.disabled = false;
        progress.textContent = "";
        const fe = apiFieldErrors(e);
        showFieldErrors(form, fe, other);
        if (Object.keys(fe).length === 0) other.textContent = errorMessage(e);
      }
    });

    this.mount.append(
      h("header", { class: "screen-head" }, h("div", {}, h("h1", {}, "計画を作る"), h("p", { class: "muted" }, "期間と受注を選ぶと、湯入れの組み合わせと日の割り付けを自動で作ります。"))),
      h("div", { class: "two-col" }, form, this.renderRecent()),
    );
    this.renderOrders();
  }

  private renderConditions(): HTMLElement {
    const s = this.plant as PlantSettings;
    const p = this.pricing as Pricing;
    const unset = p.unit_price_yen_per_kg === null || p.remelt_loss_rate === null;
    return h(
      "section",
      { class: "card" },
      h("h2", {}, "2. 条件(今の設定)"),
      h(
        "dl",
        { class: "facts" },
        h("dt", {}, "1 回の湯入れ"),
        h("dd", {}, `${kg(s.min_fill_kg, 1)} 〜 ${kg(s.pour_capacity_kg, 1)}(余り ${pct(s.remainder_tolerance_rate)} 以内)`),
        h("dt", {}, "1 日の回数"),
        h("dd", {}, `${s.default_pours_per_day} 回(日ごとの変更はカレンダーで)`),
        h("dt", {}, "単価"),
        h("dd", { class: cls(p.unit_price_yen_per_kg === null && "warn") }, p.unit_price_yen_per_kg === null ? "未設定" : `${p.unit_price_yen_per_kg.toLocaleString("ja-JP")} 円/kg`),
        h("dt", {}, "再溶解の損失率"),
        h("dd", { class: cls(p.remelt_loss_rate === null && "warn") }, p.remelt_loss_rate === null ? "未設定" : pct(p.remelt_loss_rate, 2)),
      ),
      unset && h("p", { class: "muted" }, "単価か損失率が未設定でも計画は作れます(損失額は「未設定」と出ます)。"),
      h("p", {}, h("a", { href: "#/settings" }, "設定を変える")),
    );
  }

  /** 期間の稼働日と湯入れ枠を数えて出す(カレンダーの値を数えるだけ) */
  private async loadDays(): Promise<void> {
    const seq = ++this.calendarSeq;
    const r = parsePlanForm({ periodFrom: this.from, periodTo: this.to, allOpen: true, selectedIds: [], note: "" });
    if (!r.ok) {
      this.daysInfo.replaceChildren(h("p", { class: "error-text" }, Object.values(r.errors).join("、")));
      return;
    }
    let days: CalendarDay[];
    try {
      days = (await this.ctx.api.getCalendar(r.value.period_from, r.value.period_to)).days;
    } catch (e) {
      if (seq === this.calendarSeq) this.daysInfo.replaceChildren(h("p", { class: "error-text" }, errorMessage(e)));
      return;
    }
    if (seq !== this.calendarSeq) return;
    const working = days.filter((d) => d.is_available);
    const slots = working.reduce((a, d) => a + d.pour_count, 0);
    const blocked = days.filter((d) => d.override && !d.override.is_working).length;
    const extra = days.filter((d) => d.override?.is_working && !d.default_working).length;
    this.daysInfo.replaceChildren(
      working.length === 0
        ? h("div", { class: "alert warn" }, "この期間には湯入れできる日がありません。期間かカレンダーを見直してください。")
        : h(
            "p",
            {},
            `湯入れできる日 ${working.length} 日、湯入れの枠 ${slots} 回`,
            blocked > 0 ? `(ブロックした日 ${blocked} 日を除く)` : "",
            extra > 0 ? `・休日に稼働する日 ${extra} 日を含む` : "",
          ),
      h("p", { class: "muted" }, "休み・ブロック・土曜稼働・日ごとの回数は、計画カレンダーの日付を押して変えられます。"),
    );
  }

  private renderOrders(): void {
    clear(this.orderBox);
    if (this.orders.length === 0) {
      this.orderBox.append(h("div", { class: "alert warn" }, "計画の対象(未出荷)の受注がありません。先に ", h("a", { href: "#/orders" }, "受注"), " を登録してください。"));
      return;
    }
    const radio = (value: boolean, label: string) => {
      const r = h("input", { type: "radio", name: "order-scope", checked: this.allOpen === value });
      r.addEventListener("change", () => {
        this.allOpen = value;
        this.renderOrders();
      });
      return h("label", { class: "field" }, r, label);
    };
    const before = this.orders.filter((o) => this.from && o.due_date < this.from).length;
    append(
      this.orderBox,
      h("div", { class: "row" }, radio(true, `対象の受注すべて(${this.ordersTotal} 件)`), radio(false, "選んだ受注だけ")),
      this.ordersTotal > MAX_ORDERS && h("div", { class: "alert warn" }, `対象の受注が ${this.ordersTotal} 件あります。1 回の計画に入れられるのは ${MAX_ORDERS} 件までです。出荷済みの受注を「出荷済み」にするか、受注を選んでください。`),
      before > 0 && h("p", { class: "late-text" }, `納期が期間の始まりより前の受注が ${before} 件あります(遅れとして出ます)。`),
    );
    const selectable = !this.allOpen;
    const head = h("tr", {}, h("th", {}, ""), h("th", {}, "受注コード"), h("th", {}, "部品"), h("th", { class: "num" }, "数"), h("th", {}, "納期"), h("th", {}, ""));
    const tbody = h("tbody", {});
    const count = h("span", { class: "muted" });
    const updateCount = () => (count.textContent = selectable ? `${this.selected.size} 件を選んでいます` : "");
    for (const o of this.orders) {
      const cb = h("input", { type: "checkbox", checked: this.allOpen || this.selected.has(o.id), disabled: !selectable, "aria-label": `${o.code} を選ぶ` });
      cb.addEventListener("change", () => {
        if (cb.checked) this.selected.add(o.id);
        else this.selected.delete(o.id);
        updateCount();
      });
      const early = !!this.from && o.due_date < this.from;
      const after = !!this.to && o.due_date > this.to;
      tbody.append(
        h(
          "tr",
          {},
          h("td", {}, cb),
          h("td", { class: "code" }, o.code),
          h("td", {}, h("span", { class: "code" }, o.part_code), " ", h("span", { class: "muted" }, o.part_name)),
          h("td", { class: "num" }, o.quantity.toLocaleString("ja-JP")),
          h("td", { class: cls(early && "late-text") }, o.due_date),
          h("td", { class: "muted" }, early ? "納期が期間より前" : after ? "納期が期間より後" : ""),
        ),
      );
    }
    const tools = selectable
      ? h(
          "div",
          { class: "row" },
          h(
            "button",
            {
              class: "small",
              onclick: () => {
                this.orders.forEach((o) => this.selected.add(o.id));
                this.renderOrders();
              },
            },
            "すべて選ぶ",
          ),
          h(
            "button",
            {
              class: "small",
              onclick: () => {
                this.selected.clear();
                this.renderOrders();
              },
            },
            "選ぶのをやめる",
          ),
          count,
        )
      : null;
    updateCount();
    this.orderBox.append(tools ?? "", h("div", { class: "table-scroll" }, h("table", { class: "list data" }, h("thead", {}, head), tbody)));
  }

  private renderRecent(): HTMLElement {
    return h(
      "aside",
      { class: "card recent" },
      h("h2", {}, "これまでの計画"),
      this.plans.length === 0
        ? h("p", { class: "muted" }, "まだありません")
        : h(
            "ul",
            { class: "plan-list" },
            ...this.plans.map((p) =>
              h(
                "li",
                {},
                h(
                  "a",
                  {
                    href: `?plan=${p.id}#/calendar`,
                    onclick: (e: Event) => {
                      e.preventDefault();
                      this.ctx.go("calendar", p.id);
                    },
                  },
                  `計画 #${p.id}`,
                ),
                h("span", { class: cls("state", p.state) }, p.state === "confirmed" ? "確定済み" : "下書き"),
                h("div", { class: "muted" }, `${p.period_from} 〜 ${p.period_to}・湯入れ ${p.pour_count} 回`),
                h("div", { class: "muted small-text" }, `作成 ${dateTimeLabel(p.created_at)}`),
              ),
            ),
          ),
    );
  }
}
