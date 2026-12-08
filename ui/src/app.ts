// 計画のカレンダー画面(F5 確認・手直し、F8 カレンダー)。
// Outlook の予定表のように、月表示・週表示のカレンダーに湯入れを並べ、ドラッグで手直しする。
// 計算(合計、余り、遅れ日数、確定できない箇所)はアプリ層とエンジンが行い、画面は返った値を表示するだけ。

import { ApiError, replanInputFrom, type AdjustmentInput, type Api, type CalendarDay, type Plan, type PlanSummary, type Pour, type PourItem } from "./api.js";
import {
  addDays,
  addMonths,
  eachDay,
  monthGridRange,
  monthLabel,
  parseDate,
  shortDateLabel,
  startOfMonth,
  startOfWeek,
  WEEKDAY_LABELS,
} from "./dates.js";
import { adjustmentFor, affectedLots, describeAdjustment, sameAdjustment, undoStackFrom, type DragSource, type DropTarget } from "./dnd.js";
import { clear, cls, h } from "./dom.js";
import { kg, pct, signedYen, yen } from "./format.js";

type View = "month" | "week";
type SideTab = "pour" | "late" | "violations" | "unassigned" | "history";

const DRAG_MIME = "application/x-ppos-drag";
const PREVIEW_DELAY_MS = 120;
const REASON_CHIPS = ["納期に間に合わせる", "段取りの都合", "材料の都合", "設備・人の都合", "余りを減らす"];

interface LateSummary {
  count: number;
  maxDays: number;
}

/** 湯入れに含まれる遅れ部品の件数と最大の遅れ日数(表示用の数え上げ) */
export function lateSummary(items: PourItem[]): LateSummary {
  let count = 0;
  let maxDays = 0;
  for (const it of items) {
    if (it.late_days > 0) {
      count++;
      maxDays = Math.max(maxDays, it.late_days);
    }
  }
  return { count, maxDays };
}

/** 端末の暦日(YYYY-MM-DD)。toISOString は UTC なので使わない */
function localToday(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export class CalendarApp {
  private plan: Plan | null = null;
  private days = new Map<string, CalendarDay>();
  private view: View = "month";
  private anchor = ""; // 表示中の月(または週)に含まれる日
  private selectedLot: string | null = null;
  private highlightOrder: number | null = null;
  private sideTab: SideTab = "late";
  private undoStack: number[] = [];
  private planList: PlanSummary[] = [];
  private busy = false;

  // ドラッグ中の状態
  private drag: DragSource | null = null;
  private dropEl: HTMLElement | null = null;
  private pending: AdjustmentInput | null = null;
  private previewTimer: number | undefined;
  private previewAbort: AbortController | null = null;

  private readonly root: HTMLElement;
  private readonly hover: HTMLElement;
  private readonly toastEl: HTMLElement;

  constructor(
    private readonly api: Api,
    private planId: number,
    mount: HTMLElement,
  ) {
    this.root = h("div", { class: "app" });
    this.hover = h("div", { class: "drop-preview", role: "status", "aria-live": "polite" });
    this.toastEl = h("div", { class: "toast", role: "status", "aria-live": "polite" });
    clear(mount);
    mount.append(this.root, this.hover, this.toastEl);
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !(e.target instanceof HTMLInputElement) && !(e.target instanceof HTMLTextAreaElement)) {
        e.preventDefault();
        void this.undo();
      }
    });
  }

  async start(): Promise<void> {
    await this.reloadPlan();
    await this.restoreUndoStack();
    if (this.plan) this.anchor = this.plan.period_from;
    await this.reloadDays();
    this.render();
  }

  // ---- データ ----

  private range(): { from: string; to: string } {
    if (this.view === "week") {
      const from = startOfWeek(this.anchor);
      return { from, to: addDays(from, 6) };
    }
    return monthGridRange(this.anchor);
  }

  private async reloadPlan(): Promise<void> {
    const [plan, list] = await Promise.all([this.api.getPlan(this.planId), this.api.listPlans(50, 0)]);
    this.plan = plan;
    this.planList = list.items;
    if (this.selectedLot && !this.plan.pours.some((p) => p.lot_no === this.selectedLot)) this.selectedLot = null;
  }

  private async reloadDays(): Promise<void> {
    const { from, to } = this.range();
    const res = await this.api.getCalendar(from, to, this.planId);
    this.days = new Map(res.days.map((d) => [d.date, d]));
  }

  /** 開き直したときも、それまでの手直しを「元に戻す」で戻せるようにする(履歴から作り直す) */
  private async restoreUndoStack(): Promise<void> {
    this.undoStack = [];
    if (!this.plan || this.plan.state !== "draft" || this.plan.version === 0) return;
    const res = await this.api.listAdjustments(this.plan.id);
    this.undoStack = undoStackFrom(res.items);
  }

  private async refreshAll(): Promise<void> {
    await this.reloadPlan();
    await this.reloadDays();
    this.render();
  }

  private toast(msg: string, kind: "info" | "error" = "info"): void {
    this.toastEl.textContent = msg;
    this.toastEl.className = cls("toast", "show", kind === "error" && "error");
    window.setTimeout(() => {
      if (this.toastEl.textContent === msg) this.toastEl.className = "toast";
    }, 4000);
  }

  private async handleError(e: unknown): Promise<void> {
    if (e instanceof ApiError) {
      this.toast(e.message, "error");
      if (e.status === 409) await this.refreshAll();
    } else {
      console.error(e);
      this.toast("ローカルサーバーに接続できません", "error");
    }
  }

  private orderCode(id: number): string {
    return this.plan?.orders.find((o) => o.order_id === id)?.order_code ?? `受注 ${id}`;
  }

  private violationLots(plan: Plan | null = this.plan): Map<string, string[]> {
    const m = new Map<string, string[]>();
    for (const v of plan?.violations ?? []) {
      if (!v.lot_no) continue;
      m.set(v.lot_no, [...(m.get(v.lot_no) ?? []), v.message]);
    }
    return m;
  }

  private get editable(): boolean {
    return !!this.plan && this.plan.state === "draft" && !this.busy;
  }

  // ---- 描画 ----

  private render(): void {
    clear(this.root);
    const plan = this.plan;
    if (!plan) {
      this.root.append(h("p", { class: "empty" }, "計画がありません"));
      return;
    }
    this.root.append(this.renderTopbar(plan), this.renderSummary(plan), this.renderToolbar());
    const body = h("div", { class: "body" }, this.renderCalendar(plan), this.renderSide(plan));
    this.root.append(body);
  }

  private renderTopbar(plan: Plan): HTMLElement {
    const stateLabel = plan.state === "confirmed" ? "確定済み" : "下書き";
    const vCount = plan.violations.length;
    const confirmBtn = h(
      "button",
      {
        class: "primary",
        disabled: plan.state !== "draft" || vCount > 0 || this.busy,
        title: vCount > 0 ? `直すところが ${vCount} 件あるため確定できません` : "この版を採用した計画として確定します",
        onclick: () => this.openConfirmDialog(),
      },
      plan.state === "confirmed" ? "確定済み" : "確定する",
    );
    const undoBtn = h(
      "button",
      {
        disabled: !this.editable || this.undoStack.length === 0,
        title: "直前の手直しを取り消します(Ctrl+Z)",
        onclick: () => void this.undo(),
      },
      "↶ 元に戻す",
    );
    return h(
      "header",
      { class: "topbar" },
      h(
        "div",
        { class: "title" },
        h("strong", {}, "ProcessPlanningOS"),
        this.renderPlanSelect(plan),
        plan.base_plan_id !== null &&
          h(
            "span",
            { class: "replan-label", title: "再計算で作った計画です" },
            `計画 #${plan.base_plan_id} から再計算${plan.fixed_until ? `・${shortDateLabel(plan.fixed_until)} までと 🔒 を固定` : "・🔒 を固定"}`,
          ),
        h("span", { class: cls("state", plan.state) }, stateLabel),
        plan.state === "draft" &&
          plan.confirmed_item_count > 0 &&
          h(
            "span",
            { class: "state partial", title: "受注・部品ごとに確定した部品の数です。再計算でも日と個数を変えずに残します" },
            `✔ 確定した部品 ${plan.confirmed_item_count}`,
          ),
        h("span", { class: "version" }, `版 ${plan.version}`),
        this.api.isMock && h("span", { class: "mock-badge", title: "アプリ API の代わりにダミーデータで動いています" }, "モック表示"),
      ),
      h(
        "div",
        { class: "actions" },
        undoBtn,
        h(
          "button",
          {
            title: "計画・手直し・確定の記録を CSV(ZIP)で保存します",
            onclick: () => this.openExportDialog(),
          },
          "⤓ 記録を出力(CSV)",
        ),
        h(
          "button",
          {
            disabled: this.busy,
            title: "急な注文などで、直近と鍵付きの湯入れを残して作り直します(元の計画は変わりません)",
            onclick: () => this.openReplanDialog(),
          },
          "↻ 再計算",
        ),
        confirmBtn,
      ),
    );
  }

  private renderPlanSelect(plan: Plan): HTMLElement {
    const sel = h("select", { class: "plan-select", "aria-label": "表示する計画" });
    const list = this.planList.some((p) => p.id === plan.id) ? this.planList : [...this.planList, { ...plan, pour_count: 0 } as unknown as PlanSummary];
    for (const p of list) {
      const label = `計画 #${p.id}(${p.period_from} 〜 ${p.period_to})${p.state === "confirmed" ? " 確定済み" : ""}`;
      sel.append(h("option", { value: String(p.id), selected: p.id === plan.id }, label));
    }
    sel.addEventListener("change", () => void this.switchPlan(Number(sel.value)));
    return sel;
  }

  private async switchPlan(id: number): Promise<void> {
    this.planId = id;
    this.undoStack = [];
    this.selectedLot = null;
    this.highlightOrder = null;
    const url = new URL(location.href);
    url.searchParams.set("plan", String(id));
    history.replaceState(null, "", url.toString());
    try {
      await this.reloadPlan();
      await this.restoreUndoStack();
      if (this.plan) this.anchor = this.plan.period_from;
      await this.reloadDays();
      this.render();
    } catch (e) {
      await this.handleError(e);
    }
  }

  private renderSummary(plan: Plan): HTMLElement {
    const ev = plan.evaluation;
    const late = ev.late_order_count;
    const unassignedCount = plan.unassigned.length;
    const tile = (label: string, value: string, sub: string, klass: string, tab?: SideTab) =>
      h(
        tab ? "button" : "div",
        {
          class: cls("tile", klass),
          onclick: tab
            ? () => {
                this.sideTab = tab;
                this.render();
              }
            : undefined,
        },
        h("span", { class: "tile-label" }, label),
        h("span", { class: "tile-value" }, value),
        h("span", { class: "tile-sub" }, sub),
      );
    return h(
      "section",
      { class: "summary", "aria-label": "計画のまとめ" },
      tile(
        "遅れる受注",
        `${late}件`,
        late > 0 ? `合計 ${ev.total_late_days} 稼働日・最大 ${ev.max_late_days} 日` : "すべて納期内",
        late > 0 ? "late" : "ok",
        "late",
      ),
      tile(
        "直すところ",
        `${plan.violations.length}件`,
        plan.violations.length > 0 ? "残っていると確定できません" : "確定できます",
        plan.violations.length > 0 ? "warn" : "ok",
        "violations",
      ),
      tile("計画に入らない部品", `${unassignedCount}件`, kg(ev.unassigned_kg), unassignedCount > 0 ? "late" : "ok", "unassigned"),
      tile("湯入れ", `${ev.pour_count}回`, `アルミ ${kg(ev.total_metal_kg)}`, "neutral"),
      tile("余り", pct(ev.remainder_rate), kg(ev.total_remainder_kg), "neutral"),
      tile(
        "損失額",
        yen(ev.loss_amount_yen),
        `再溶解 ${yen(ev.remelt_amount_yen)}・防いだ額 ${signedYen(plan.difference.loss_amount_yen)}`,
        "neutral",
      ),
    );
  }

  private renderToolbar(): HTMLElement {
    const step = (n: number) => async () => {
      this.anchor = this.view === "month" ? addMonths(this.anchor, n) : addDays(this.anchor, 7 * n);
      await this.reloadDays().catch((e) => this.handleError(e));
      this.render();
    };
    const label = this.view === "month" ? monthLabel(startOfMonth(this.anchor)) : this.weekLabel();
    const viewBtn = (v: View, text: string) =>
      h(
        "button",
        {
          class: cls("seg", this.view === v && "on"),
          "aria-pressed": this.view === v ? "true" : "false",
          onclick: async () => {
            this.view = v;
            await this.reloadDays().catch((e) => this.handleError(e));
            this.render();
          },
        },
        text,
      );
    return h(
      "div",
      { class: "toolbar" },
      h(
        "button",
        {
          onclick: async () => {
            if (!this.plan) return;
            this.anchor = this.plan.period_from;
            await this.reloadDays().catch((e) => this.handleError(e));
            this.render();
          },
        },
        "計画の初日",
      ),
      h("button", { class: "icon", "aria-label": "前へ", onclick: step(-1) }, "‹"),
      h("button", { class: "icon", "aria-label": "次へ", onclick: step(1) }, "›"),
      h("h2", { class: "range-label" }, label),
      h("div", { class: "segmented", role: "group", "aria-label": "表示" }, viewBtn("month", "月"), viewBtn("week", "週")),
      h(
        "div",
        { class: "legend" },
        h("span", { class: "lg lg-normal" }, "湯入れ"),
        h("span", { class: "lg lg-late" }, "遅れを含む"),
        h("span", { class: "lg lg-warn" }, "⚠ 範囲外など"),
        h("span", { class: "lg lg-off" }, "休み・ブロック"),
        h("span", { class: "lg-text" }, "🔒 鍵付き・📌 固定・✔ 確定した部品"),
      ),
      h("span", { class: "hint" }, this.editable ? "湯入れや部品をドラッグして手直しできます" : ""),
    );
  }

  private weekLabel(): string {
    const from = startOfWeek(this.anchor);
    return `${shortDateLabel(from)} 〜 ${shortDateLabel(addDays(from, 6))}`;
  }

  private renderCalendar(plan: Plan): HTMLElement {
    const { from, to } = this.range();
    const dates = eachDay(from, to);
    const month = this.anchor.slice(0, 7);
    const byDate = new Map<string, Pour[]>();
    for (const p of plan.pours) byDate.set(p.date, [...(byDate.get(p.date) ?? []), p]);
    const vLots = this.violationLots();

    const grid = h("div", { class: cls("grid", this.view), role: "grid", "aria-label": "湯入れのカレンダー" });
    for (const w of WEEKDAY_LABELS) grid.append(h("div", { class: cls("dow", (w === "土" || w === "日") && "weekend"), role: "columnheader" }, w));
    for (const date of dates) {
      grid.append(this.renderDay(date, byDate.get(date) ?? [], vLots, this.view === "month" && date.slice(0, 7) !== month, plan));
    }
    return h("div", { class: "calendar" }, grid);
  }

  private renderDay(date: string, pours: Pour[], vLots: Map<string, string[]>, outside: boolean, plan: Plan): HTMLElement {
    const day = this.days.get(date);
    const available = day?.is_available ?? false;
    const inPeriod = date >= plan.period_from && date <= plan.period_to;
    const note = day?.override?.reason ?? day?.holiday_name ?? (day && !available ? "休み" : "");
    const head = h(
      "button",
      {
        class: "day-head",
        title: "この日の稼働・ブロック・湯入れ回数を変える",
        onclick: () => this.openDayDialog(date),
      },
      h("span", { class: "dnum" }, String(parseDate(date).getUTCDate())),
      this.view === "week" && h("span", { class: "dlabel" }, shortDateLabel(date)),
      note && h("span", { class: cls("dnote", day?.holiday_name && "holiday") }, note),
      day && available && day.pour_count > 1 && h("span", { class: "dcount" }, `${day.pour_count}回`),
    );
    const cell = h(
      "div",
      {
        class: cls("day", !available && "off", outside && "outside", inPeriod && "in-period", day?.override && "overridden"),
        role: "gridcell",
        "data-date": date,
      },
      head,
    );

    const sorted = [...pours].sort((a, b) => a.pour_index - b.pour_index);
    const maxIndex = Math.max(day?.pour_count ?? 0, ...sorted.map((p) => p.pour_index), 0);
    const slots = h("div", { class: "slots" });
    for (let i = 1; i <= Math.max(maxIndex, 1); i++) {
      const here = sorted.filter((p) => p.pour_index === i);
      if (here.length > 0) {
        for (const p of here) slots.append(this.renderPour(p, vLots.get(p.lot_no) ?? []));
      } else {
        // 計画の期間外の日は、稼働日でも湯入れを置けない(エンジンに渡す稼働可能日は期間の中だけ)
        slots.append(this.renderSlot(date, i, inPeriod && available && i <= (day?.pour_count ?? 0), inPeriod));
      }
    }
    cell.append(slots);
    return cell;
  }

  private renderSlot(date: string, index: number, usable: boolean, inPeriod: boolean): HTMLElement {
    const el = h(
      "div",
      { class: cls("slot", !usable && "unusable", !inPeriod && "out-period"), "data-date": date, "data-index": String(index) },
      usable ? `${index}回目 空き` : inPeriod ? "置けない日" : "計画の期間外",
    );
    this.bindDrop(el, { type: "slot", date, pour_index: index });
    return el;
  }

  private renderPour(p: Pour, problems: string[]): HTMLElement {
    const late = lateSummary(p.items);
    const nConfirmed = p.items.filter((it) => it.confirmed).length;
    const plan = this.plan as Plan;
    const fillPct = Math.min(100, (p.total_kg / plan.settings.pour_capacity_kg) * 100);
    const highlighted = this.highlightOrder !== null && p.items.some((it) => it.order_id === this.highlightOrder);
    const el = h(
      "div",
      {
        class: cls(
          "pour",
          p.fixed && "fixed",
          p.locked && "locked",
          nConfirmed > 0 && "has-confirmed",
          late.count > 0 && "late",
          problems.length > 0 && "warn",
          this.selectedLot === p.lot_no && "selected",
          highlighted && "hl",
        ),
        // 確定した部品のある湯入れは日を動かせない(先に確定を外す)
        draggable: this.editable && nConfirmed === 0 ? "true" : "false",
        tabindex: "0",
        "data-lot": p.lot_no,
        title: problems.join("\n") || `${p.lot_no}: ${kg(p.total_kg, 3)}(余り ${kg(p.remainder_kg, 3)})`,
        onclick: () => {
          this.selectedLot = p.lot_no;
          this.sideTab = "pour";
          this.render();
        },
        onkeydown: (e: Event) => {
          if ((e as KeyboardEvent).key === "Enter") {
            this.selectedLot = p.lot_no;
            this.sideTab = "pour";
            this.render();
          }
        },
      },
      h(
        "div",
        { class: "pour-head" },
        problems.length > 0 && h("span", { class: "mark-warn", "aria-label": "直すところあり" }, "⚠"),
        h("span", { class: "lot" }, p.lot_no),
        p.locked && h("span", { class: "mark-lock", title: "鍵付き: 再計算でもこの湯入れは動かしません" }, "🔒"),
        p.fixed && !p.locked && h("span", { class: "mark-fixed", title: "直近の湯入れとして固定して残しました" }, "📌"),
        nConfirmed > 0 &&
          h(
            "span",
            { class: "mark-confirmed", title: `確定した部品が ${nConfirmed} 件あります。再計算でも日と個数を変えずに残します` },
            `✔${nConfirmed}`,
          ),
        h("span", { class: "kg" }, kg(p.total_kg)),
      ),
      h("div", { class: "fill", "aria-hidden": "true" }, h("div", { class: "bar", style: `width:${fillPct.toFixed(1)}%` })),
      (late.count > 0 || problems.length > 0) &&
        h(
          "div",
          { class: "badges" },
          late.count > 0 && h("span", { class: "badge late" }, `遅れ ${late.count}件・最大${late.maxDays}日`),
          problems.length > 0 && h("span", { class: "badge warn" }, problems.length > 1 ? `要修正 ${problems.length}` : "要修正"),
        ),
    );
    if (this.view === "week") {
      const list = h("ul", { class: "items" });
      for (const it of p.items) list.append(this.renderItem(p, it, true));
      el.append(list);
    }
    if (nConfirmed === 0) this.bindDrag(el, { type: "pour", lot_no: p.lot_no, date: p.date, pour_index: p.pour_index });
    this.bindDrop(el, { type: "pour", lot_no: p.lot_no, date: p.date, pour_index: p.pour_index });
    return el;
  }

  private renderItem(p: Pour, it: PourItem, compact: boolean): HTMLElement {
    const plan = this.plan as Plan;
    const orderItems = plan.pours.flatMap((q) => q.items.filter((x) => x.order_id === it.order_id));
    const orderAllConfirmed = orderItems.every((x) => x.confirmed);
    const el = h(
      "li",
      {
        class: cls("item", it.late_days > 0 && "late", it.confirmed && "confirmed", this.highlightOrder === it.order_id && "hl"),
        draggable: this.editable && !it.confirmed ? "true" : "false",
        title:
          `${it.order_code} ${it.part_name} ×${it.quantity}(${kg(it.weight_kg, 3)})納期 ${it.due_date}` +
          (it.confirmed ? "\n確定済み: 再計算でも日と個数を変えません。動かすときは先に確定を外してください" : ""),
      },
      h("span", { class: "grip", "aria-hidden": "true" }, it.confirmed ? "✔" : "⋮⋮"),
      h("span", { class: "ocode" }, it.order_code),
      !compact && h("span", { class: "pname" }, it.part_name),
      h("span", { class: "qty" }, `×${it.quantity}`),
      !compact && h("span", { class: "ikg" }, kg(it.weight_kg, 2)),
      !compact && h("span", { class: "due" }, `納期 ${shortDateLabel(it.due_date)}`),
      it.late_days > 0 && h("span", { class: "badge late" }, `${it.late_days}日遅れ`),
      it.confirmed && h("span", { class: "badge confirmed" }, "確定"),
      !compact &&
        plan.state === "draft" &&
        h(
          "span",
          { class: "confirm-btns" },
          h(
            "button",
            {
              class: cls("confirm-btn", it.confirmed && "on"),
              disabled: !this.editable,
              title: it.confirmed
                ? "この湯入れのこの部品の確定を外します"
                : "この湯入れのこの部品だけを確定します。再計算でも日と個数を変えず、湯入れの残りを埋め直します",
              onclick: () => void this.toggleConfirm(it, it.confirmed ? "unconfirm_items" : "confirm_items", p.lot_no),
            },
            it.confirmed ? "確定を外す" : "✔ 部品を確定",
          ),
          orderItems.length > 1 &&
            h(
              "button",
              {
                class: "confirm-btn",
                disabled: !this.editable,
                title: orderAllConfirmed
                  ? `受注 ${it.order_code} の、計画に入っている部品すべての確定を外します`
                  : `受注 ${it.order_code} の、計画に入っている部品(${orderItems.length} か所)をすべて確定します`,
                onclick: () => void this.toggleConfirm(it, orderAllConfirmed ? "unconfirm_items" : "confirm_items", null),
              },
              orderAllConfirmed ? "受注の確定を外す" : `✔ 受注ごと確定(${orderItems.length} か所)`,
            ),
        ),
    );
    el.addEventListener("click", (e) => e.stopPropagation());
    if (!it.confirmed) this.bindDrag(el, { type: "item", lot_no: p.lot_no, order_id: it.order_id, quantity: it.quantity });
    return el;
  }

  // ---- サイドパネル ----

  private renderSide(plan: Plan): HTMLElement {
    const tabs: [SideTab, string, number | null][] = [
      ["pour", "湯入れ", null],
      ["late", "遅れ", plan.evaluation.late_order_count],
      ["violations", "要修正", plan.violations.length],
      ["unassigned", "未割付", plan.unassigned.length],
      ["history", "履歴", null],
    ];
    const tabBar = h("div", { class: "tabs", role: "tablist" });
    for (const [id, label, n] of tabs) {
      tabBar.append(
        h(
          "button",
          {
            class: cls("tab", this.sideTab === id && "on", id === "late" && !!n && "late", id === "violations" && !!n && "warn"),
            role: "tab",
            "aria-selected": this.sideTab === id ? "true" : "false",
            onclick: () => {
              this.sideTab = id;
              this.render();
            },
          },
          label,
          n !== null && h("span", { class: "count" }, String(n)),
        ),
      );
    }
    const panel = h("div", { class: "panel", role: "tabpanel" });
    switch (this.sideTab) {
      case "pour":
        panel.append(this.renderPourDetail(plan));
        break;
      case "late":
        panel.append(this.renderLateList(plan));
        break;
      case "violations":
        panel.append(this.renderViolations(plan));
        break;
      case "unassigned":
        panel.append(this.renderUnassigned(plan));
        break;
      case "history":
        panel.append(this.renderHistory());
        break;
    }
    return h("aside", { class: "side" }, tabBar, panel);
  }

  private renderPourDetail(plan: Plan): HTMLElement {
    const p = plan.pours.find((x) => x.lot_no === this.selectedLot);
    if (!p) return h("p", { class: "muted" }, "カレンダーの湯入れを選ぶと、中の部品が出ます。部品はここからほかの湯入れや空いた枠へドラッグできます。");
    const problems = this.violationLots().get(p.lot_no) ?? [];
    const list = h("ul", { class: "items detail" });
    for (const it of p.items) list.append(this.renderItem(p, it, false));
    return h(
      "div",
      {},
      h("h3", {}, `${p.lot_no} · ${shortDateLabel(p.date)} ${p.pour_index}回目`),
      h(
        "div",
        { class: "lock-row" },
        h(
          "button",
          {
            class: cls("lock-btn", p.locked && "on"),
            disabled: !this.editable,
            "aria-pressed": p.locked ? "true" : "false",
            onclick: () => void this.toggleLock(p),
          },
          p.locked ? "🔒 鍵を外す" : "🔓 鍵をかける",
        ),
        h(
          "span",
          { class: "muted" },
          p.locked
            ? "再計算しても、この湯入れはこのまま残ります。"
            : p.fixed
              ? "直近の湯入れとして固定して残しました。"
              : "鍵をかけると、再計算してもこの湯入れを動かしません。",
        ),
      ),
      problems.length > 0 && h("div", { class: "alert warn" }, ...problems.map((m) => h("div", {}, `⚠ ${m}`))),
      plan.state === "draft" &&
        h(
          "p",
          { class: "muted small" },
          p.items.some((it) => it.confirmed)
            ? "✔ の部品は確定済みです。再計算でも日と個数を変えず、この湯入れの残りの重さを、確定していない部品や新しい注文で埋め直します。"
            : "部品を確定すると、再計算でもその部品の日と個数を変えません(湯入れの残りは埋め直します)。受注ごとにもまとめて確定できます。",
        ),
      h(
        "dl",
        { class: "facts" },
        h("dt", {}, "合計"),
        h("dd", {}, kg(p.total_kg, 3)),
        h("dt", {}, "余り"),
        h("dd", {}, `${kg(p.remainder_kg, 3)}(${pct(p.remainder_rate)})`),
        h("dt", {}, "損失額"),
        h("dd", {}, `${yen(p.money.loss_amount_yen)}(再溶解 ${yen(p.money.remelt_amount_yen)})`),
      ),
      h("h4", {}, `部品 ${p.items.length} 件`),
      list,
    );
  }

  private renderLateList(plan: Plan): HTMLElement {
    const late = plan.orders
      .filter((o) => (o.late_days ?? 0) > 0)
      .sort((a, b) => (b.late_days ?? 0) - (a.late_days ?? 0) || a.order_code.localeCompare(b.order_code));
    const pending = plan.orders.filter((o) => o.unassigned_quantity > 0);
    if (late.length === 0 && pending.length === 0) return h("p", { class: "muted" }, "遅れる受注はありません。");
    const table = h(
      "table",
      { class: "list" },
      h("thead", {}, h("tr", {}, h("th", {}, "受注"), h("th", {}, "納期"), h("th", {}, "完了"), h("th", { class: "num" }, "遅れ"))),
    );
    const tbody = h("tbody", {});
    for (const o of late) {
      tbody.append(
        h(
          "tr",
          {
            class: cls("late", this.highlightOrder === o.order_id && "hl"),
            onclick: () => this.focusOrder(o.order_id),
            title: "この受注を含む湯入れをカレンダーで強調します",
          },
          h("td", {}, o.order_code),
          h("td", {}, shortDateLabel(o.due_date)),
          h("td", {}, o.completion_date ? shortDateLabel(o.completion_date) : "—"),
          h("td", { class: "num" }, `${o.late_days}日`),
        ),
      );
    }
    table.append(tbody);
    return h(
      "div",
      {},
      h("p", { class: "lead late" }, `遅れる受注 ${late.length} 件(合計 ${plan.evaluation.total_late_days} 稼働日、最大 ${plan.evaluation.max_late_days} 日)`),
      late.length > 0 && table,
      pending.length > 0 &&
        h("p", { class: "muted" }, `ほかに、計画に入らない部品があるため完了日が決まらない受注が ${pending.length} 件あります(未割付を見る)。`),
    );
  }

  private renderViolations(plan: Plan): HTMLElement {
    if (plan.violations.length === 0) return h("p", { class: "muted" }, "直すところはありません。この版で確定できます。");
    const ul = h("ul", { class: "violations" });
    for (const v of plan.violations) {
      ul.append(
        h(
          "li",
          {
            onclick: () => {
              if (v.lot_no) {
                this.selectedLot = v.lot_no;
                if (v.date) this.anchor = v.date;
                this.sideTab = "pour";
                void this.reloadDays().then(() => this.render());
              }
            },
          },
          h("span", { class: "mark-warn" }, "⚠"),
          v.message,
        ),
      );
    }
    return h("div", {}, h("p", { class: "lead warn" }, `直すところが ${plan.violations.length} 件あります。残っていると確定できません。`), ul);
  }

  private renderUnassigned(plan: Plan): HTMLElement {
    if (plan.unassigned.length === 0) return h("p", { class: "muted" }, "すべての部品が計画に入っています。");
    const reason = { CANNOT_FILL: "湯入れの下限に届かない", NO_AVAILABLE_DAY: "置ける日がない" } as const;
    const tbody = h("tbody", {});
    for (const u of plan.unassigned) {
      const row = h(
          "tr",
          {
            class: "drag-row",
            draggable: this.editable ? "true" : "false",
            title: this.editable ? "カレンダーの湯入れや空いた枠へドラッグして計画に入れます" : "",
          },
          h("td", {}, u.order_code),
          h("td", {}, u.part_name),
          h("td", { class: "num" }, `×${u.quantity}`),
          h("td", { class: "num" }, kg(u.weight_kg, 2)),
          h("td", {}, reason[u.reason]),
        );
      this.bindDrag(row, { type: "unassigned", order_id: u.order_id, quantity: u.quantity });
      tbody.append(row);
    }
    return h(
      "div",
      {},
      h("p", { class: "lead late" }, `計画に入らない部品 ${plan.unassigned.length} 件(${kg(plan.evaluation.unassigned_kg)})`),
      this.editable && h("p", { class: "muted" }, "行をカレンダーの湯入れや空いた枠へドラッグすると、計画に入れられます。"),
      h(
        "table",
        { class: "list" },
        h("thead", {}, h("tr", {}, h("th", {}, "受注"), h("th", {}, "部品"), h("th", { class: "num" }, "数"), h("th", { class: "num" }, "重さ"), h("th", {}, "理由"))),
        tbody,
      ),
    );
  }

  private renderHistory(): HTMLElement {
    const box = h("div", {}, h("p", { class: "muted" }, "読み込み中…"));
    this.api
      .listAdjustments(this.planId)
      .then((res) => {
        clear(box);
        if (res.items.length === 0) {
          box.append(h("p", { class: "muted" }, "まだ手直しはありません。"));
          return;
        }
        const ol = h("ol", { class: "history", reversed: true });
        for (const a of [...res.items].reverse()) {
          const input = { kind: a.kind, [a.kind]: a.detail, reason: a.reason } as unknown as AdjustmentInput;
          ol.append(
            h(
              "li",
              {},
              h("div", { class: "hv" }, `版 ${a.version}`),
              h("div", {}, describeAdjustment(input, (id) => this.orderCode(id))),
              h("div", { class: "muted" }, `理由: ${a.reason || "(未入力)"}`),
            ),
          );
        }
        box.append(ol);
      })
      .catch((e) => this.handleError(e));
    return box;
  }

  private async focusOrder(orderId: number): Promise<void> {
    this.highlightOrder = this.highlightOrder === orderId ? null : orderId;
    const first = this.plan?.pours.find((p) => p.items.some((it) => it.order_id === orderId));
    if (this.highlightOrder !== null && first) {
      const { from, to } = this.range();
      if (first.date < from || first.date > to) {
        this.anchor = first.date;
        await this.reloadDays().catch((e) => this.handleError(e));
      }
    }
    this.render();
  }

  // ---- ドラッグ ----

  private bindDrag(el: HTMLElement, source: DragSource): void {
    el.addEventListener("dragstart", (e) => {
      if (!this.editable) {
        e.preventDefault();
        return;
      }
      e.stopPropagation();
      this.drag = source;
      e.dataTransfer?.setData(DRAG_MIME, JSON.stringify(source));
      e.dataTransfer?.setData("text/plain", source.type === "pour" ? source.lot_no : `${source.type === "item" ? source.lot_no : "unassigned"}:${source.order_id}`);
      if (e.dataTransfer) e.dataTransfer.effectAllowed = "move";
      // 描画が終わってから見た目を変える(ドラッグの影に残さない)
      window.setTimeout(() => {
        this.root.classList.add("dragging", `dragging-${source.type}`);
        el.classList.add("drag-src");
      }, 0);
    });
    el.addEventListener("dragend", () => {
      el.classList.remove("drag-src");
      this.endDrag();
    });
  }

  private bindDrop(el: HTMLElement, target: DropTarget): void {
    el.addEventListener("dragover", (e) => {
      if (!this.drag) return;
      const input = this.plan ? adjustmentFor(this.drag, target, this.plan.version) : null;
      if (!input) return;
      e.preventDefault();
      e.stopPropagation();
      if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
      if (this.dropEl !== el) this.enterTarget(el, input);
    });
    el.addEventListener("dragleave", (e) => {
      if (this.dropEl === el && !el.contains(e.relatedTarget as Node | null)) this.leaveTarget();
    });
    el.addEventListener("drop", (e) => {
      if (!this.drag || !this.plan) return;
      e.preventDefault();
      e.stopPropagation();
      const source = this.drag;
      const input = adjustmentFor(source, target, this.plan.version);
      this.endDrag();
      if (input) this.openAdjustDialog(source, target, input);
    });
  }

  private enterTarget(el: HTMLElement, input: AdjustmentInput): void {
    this.leaveTarget();
    this.dropEl = el;
    el.classList.add("drop-over");
    this.pending = input;
    this.showHover(el, h("div", { class: "muted" }, "確かめています…"));
    window.clearTimeout(this.previewTimer);
    this.previewTimer = window.setTimeout(() => void this.runPreview(el, input), PREVIEW_DELAY_MS);
  }

  private leaveTarget(): void {
    if (this.dropEl) this.dropEl.classList.remove("drop-over", "drop-ok", "drop-bad");
    this.dropEl = null;
    this.pending = null;
    window.clearTimeout(this.previewTimer);
    this.previewAbort?.abort();
    this.hover.classList.remove("show");
  }

  private endDrag(): void {
    this.leaveTarget();
    this.drag = null;
    this.root.classList.remove("dragging", "dragging-pour", "dragging-item");
  }

  private async runPreview(el: HTMLElement, input: AdjustmentInput): Promise<void> {
    if (!this.plan) return;
    this.previewAbort?.abort();
    const ac = new AbortController();
    this.previewAbort = ac;
    try {
      const after = await this.api.previewAdjustment(this.plan.id, input, ac.signal);
      if (ac.signal.aborted || !sameAdjustment(this.pending, input)) return;
      const { node, ok } = this.previewSummary(this.plan, after, input);
      el.classList.toggle("drop-ok", ok);
      el.classList.toggle("drop-bad", !ok);
      this.showHover(el, node);
    } catch (e) {
      if (ac.signal.aborted || (e instanceof DOMException && e.name === "AbortError")) return;
      if (e instanceof ApiError) {
        el.classList.add("drop-bad");
        this.showHover(el, h("div", { class: "warn" }, e.message));
      }
    }
  }

  /** 手直しの前後を比べた表示。ok は「新しく直すところが増えない」 */
  private previewSummary(before: Plan, after: Plan, input: AdjustmentInput): { node: HTMLElement; ok: boolean } {
    const lots = new Set(affectedLots(input));
    // 部品を空いた枠へ動かすと新しい湯入れができる(番号はアプリ層が振る)
    for (const p of after.pours) if (!before.pours.some((b) => b.lot_no === p.lot_no)) lots.add(p.lot_no);
    const vAfter = this.violationLots(after);
    const rows = h("ul", { class: "pv-lots" });
    for (const lot of lots) {
      const b = before.pours.find((p) => p.lot_no === lot);
      const a = after.pours.find((p) => p.lot_no === lot);
      const problems = vAfter.get(lot) ?? [];
      rows.append(
        h(
          "li",
          { class: cls(problems.length > 0 && "warn") },
          h("strong", {}, lot),
          " ",
          a ? `${b ? `${kg(b.total_kg)} → ` : "新しい湯入れ "}${kg(a.total_kg)}${b && a.date !== b.date ? `(${shortDateLabel(a.date)} へ)` : ""}` : "空になり消えます",
          problems.length > 0 && h("div", { class: "pv-problem" }, `⚠ ${problems[0]}`),
        ),
      );
    }
    const lb = before.evaluation.late_order_count;
    const la = after.evaluation.late_order_count;
    const vb = before.violations.length;
    const va = after.violations.length;
    const node = h(
      "div",
      {},
      h("div", { class: "pv-title" }, describeAdjustment(input, (id) => this.orderCode(id))),
      rows,
      h(
        "div",
        { class: cls("pv-delta", la > lb && "late") },
        `遅れる受注 ${lb}件 → ${la}件(合計 ${before.evaluation.total_late_days} → ${after.evaluation.total_late_days} 稼働日)`,
      ),
      h("div", { class: cls("pv-delta", va > vb && "warn") }, `直すところ ${vb}件 → ${va}件`),
      before.unassigned.length !== after.unassigned.length &&
        h("div", { class: "pv-delta" }, `計画に入らない部品 ${before.unassigned.length}件 → ${after.unassigned.length}件`),
    );
    return { node, ok: va <= vb };
  }

  private showHover(anchor: HTMLElement, content: HTMLElement): void {
    clear(this.hover);
    this.hover.append(content);
    const r = anchor.getBoundingClientRect();
    const w = 300;
    const left = Math.min(window.innerWidth - w - 8, Math.max(8, r.right + 8));
    const top = Math.min(window.innerHeight - 160, Math.max(8, r.top));
    this.hover.style.left = `${left}px`;
    this.hover.style.top = `${top}px`;
    this.hover.style.width = `${w}px`;
    this.hover.classList.add("show");
  }

  // ---- ダイアログ ----

  private dialog(title: string, body: HTMLElement, actions: HTMLElement[]): HTMLDialogElement {
    const dlg = h("dialog", { class: "dlg" }, h("h3", {}, title), body, h("div", { class: "dlg-actions" }, ...actions));
    dlg.addEventListener("close", () => dlg.remove());
    document.body.append(dlg);
    dlg.showModal();
    return dlg;
  }

  private openAdjustDialog(source: DragSource, target: DropTarget, initial: AdjustmentInput): void {
    if (!this.plan) return;
    const plan = this.plan;
    let input = initial;
    const previewBox = h("div", { class: "dlg-preview" }, h("div", { class: "muted" }, "確かめています…"));
    const refresh = async () => {
      try {
        const after = await this.api.previewAdjustment(plan.id, input);
        clear(previewBox);
        previewBox.append(this.previewSummary(plan, after, input).node);
      } catch (e) {
        clear(previewBox);
        previewBox.append(h("div", { class: "warn" }, e instanceof ApiError ? e.message : "確かめられませんでした"));
      }
    };
    const body = h("div", { class: "dlg-body" });
    if (source.type !== "pour" && source.quantity > 1) {
      const qty = h("input", { type: "number", min: "1", max: String(source.quantity), value: String(source.quantity), class: "qty-input" });
      qty.addEventListener("change", () => {
        const q = Number(qty.value);
        const next = adjustmentFor(source, target, plan.version, Number.isFinite(q) ? q : source.quantity);
        if (next) {
          input = next;
          qty.value = String(next.move_item?.quantity ?? source.quantity);
          void refresh();
        }
      });
      body.append(h("label", { class: "field" }, "動かす数", qty, h("span", { class: "muted" }, ` / ${source.quantity} 個`)));
    }
    body.append(previewBox);
    const reason = h("textarea", { rows: "2", placeholder: "例: 納期の早い受注を先にするため", maxlength: "2000" });
    const chips = h("div", { class: "chips" });
    for (const c of REASON_CHIPS) {
      chips.append(
        h(
          "button",
          {
            type: "button",
            class: "chip",
            onclick: () => {
              reason.value = reason.value ? `${reason.value}、${c}` : c;
              reason.focus();
            },
          },
          c,
        ),
      );
    }
    body.append(h("label", { class: "field col" }, "手直しの理由(記録に残ります。できるだけ書いてください)", chips, reason));
    const ok = h("button", { class: "primary" }, "記録する");
    const cancel = h("button", {}, "やめる");
    const dlg = this.dialog("手直しを記録する", body, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      ok.disabled = true;
      const version = plan.version;
      try {
        await this.api.createAdjustment(plan.id, { ...input, reason: reason.value.trim() || null });
        this.undoStack.push(version);
        dlg.close();
        if (input.kind === "move_item" && input.move_item?.to_lot_no) this.selectedLot = input.move_item.to_lot_no;
        await this.refreshAll();
        const vc = this.plan?.violations.length ?? 0;
        this.toast(vc > 0 ? `記録しました。直すところが ${vc} 件あります` : "記録しました");
      } catch (e) {
        ok.disabled = false;
        dlg.close();
        await this.handleError(e);
      }
    });
    void refresh();
    reason.focus();
  }

  private async toggleLock(p: Pour): Promise<void> {
    if (!this.plan || !this.editable) return;
    const kind = p.locked ? "unlock_pour" : "lock_pour";
    const version = this.plan.version;
    this.busy = true;
    try {
      await this.api.createAdjustment(this.plan.id, {
        kind,
        base_version: version,
        [kind]: { lot_no: p.lot_no },
        reason: p.locked ? "鍵を外す" : "鍵をかける",
      });
      this.undoStack.push(version);
      this.busy = false;
      await this.refreshAll();
      this.toast(p.locked ? `${p.lot_no} の鍵を外しました` : `${p.lot_no} に鍵をかけました`);
    } catch (e) {
      this.busy = false;
      await this.handleError(e);
    }
  }

  /** 受注・部品ごとの確定(v0.4.0)。lotNo を渡せばその湯入れの部品だけ、null なら受注ごと */
  private async toggleConfirm(it: PourItem, kind: "confirm_items" | "unconfirm_items", lotNo: string | null): Promise<void> {
    if (!this.plan || !this.editable) return;
    const version = this.plan.version;
    const on = kind === "confirm_items";
    this.busy = true;
    try {
      await this.api.createAdjustment(this.plan.id, {
        kind,
        base_version: version,
        [kind]: { order_id: it.order_id, lot_no: lotNo },
        reason: lotNo ? (on ? "部品を確定する" : "部品の確定を外す") : on ? "受注ごと確定する" : "受注の確定を外す",
      });
      this.undoStack.push(version);
      this.busy = false;
      await this.refreshAll();
      const what = lotNo ? `${lotNo} の ${it.order_code}` : `受注 ${it.order_code} の部品すべて`;
      this.toast(on ? `${what}を確定しました` : `${what}の確定を外しました`);
    } catch (e) {
      this.busy = false;
      await this.handleError(e);
    }
  }

  private openReplanDialog(): void {
    if (!this.plan) return;
    const plan = this.plan;
    const asOf = h("input", { type: "date", class: "date-input", value: "" });
    const horizon = h("input", { type: "number", min: "0", max: "10", value: "", placeholder: "既定", class: "qty-input" });
    const periodTo = h("input", { type: "date", class: "date-input", value: plan.period_to });
    const note = h("textarea", { rows: "2", placeholder: "例: RUSH01 の急ぎの注文が入ったため", maxlength: "2000" });
    const locked = plan.pours.filter((p) => p.locked).length;
    const confirmedItems = plan.confirmed_item_count;
    const horizonText = plan.replan_horizon_until
      ? `今日を基準にすると、${shortDateLabel(plan.replan_horizon_until)} までの湯入れが直近として固定されます。`
      : "今日を基準にすると、直近として固定される湯入れはこの計画の期間にありません。";
    const body = h(
      "div",
      { class: "dlg-body" },
      h(
        "p",
        {},
        "直近の湯入れと 🔒 鍵付きの湯入れはそのまま残し、✔ 確定した部品は日と個数を変えずに残して、その湯入れの残りを埋め直します。それ以外は、新しく入った注文も含めて作り直します。結果は新しい計画(下書き)になり、この計画は変わりません。",
      ),
      plan.state === "draft" &&
        h(
          "p",
          { class: "dlg-warn" },
          confirmedItems > 0
            ? `⚠ この計画は下書きで、確定した部品は ${confirmedItems} 件です。基準日より前の湯入れのうち、確定していない部品は済みとして数えないため、作り直しに入ります。済んだ湯入れがあれば、先に部品や受注を確定するか、計画全体を確定してください。`
            : "⚠ この計画はまだ下書きです。下書きのまま再計算すると、基準日より前の湯入れを済みとして数えないため、その分も作り直しに入り、遅れが大きく出ます。先に部品・受注ごとに確定するか、「確定する」でこの計画を確定してから再計算してください。",
        ),
      h("p", { class: "muted" }, `${horizonText} 鍵付きの湯入れは ${locked} 件、確定した部品は ${confirmedItems} 件です。`),
      h("label", { class: "field" }, "基準日", asOf, h("span", { class: "muted" }, " 空欄なら今日。これより前の湯入れは済みとみなします")),
      h("label", { class: "field" }, "直近として固定する稼働日", horizon, h("span", { class: "muted" }, " 日(空欄なら既定の 2 日)")),
      h("label", { class: "field" }, "期間の終わり", periodTo),
      h("label", { class: "field col" }, "メモ(再計算の理由)", note),
    );
    const ok = h("button", { class: "primary" }, "再計算する");
    const cancel = h("button", {}, "やめる");
    const dlg = this.dialog("急な注文に合わせて再計算する", body, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      ok.disabled = true;
      ok.textContent = "計算しています…";
      try {
        const next = await this.api.replanPlan(
          plan.id,
          replanInputFrom({ asOf: asOf.value, horizon: horizon.value, periodTo: periodTo.value, note: note.value }),
        );
        dlg.close();
        await this.switchPlan(next.id);
        this.toast(`計画 #${next.id} を作りました(計画 #${plan.id} はそのままです)`);
      } catch (e) {
        dlg.close();
        await this.handleError(e);
      }
    });
  }

  private async undo(): Promise<void> {
    if (!this.plan || !this.editable) return;
    const to = this.undoStack.pop();
    if (to === undefined) return;
    this.busy = true;
    try {
      await this.api.createAdjustment(this.plan.id, {
        kind: "revert",
        base_version: this.plan.version,
        revert: { to_version: to },
        reason: "元に戻す",
      });
      this.busy = false;
      await this.refreshAll();
      this.toast(`版 ${to} の状態に戻しました`);
    } catch (e) {
      this.busy = false;
      await this.handleError(e);
    }
  }

  private openExportDialog(): void {
    const today = localToday();
    const from = h("input", { type: "date", class: "date-input", value: addDays(today, -30) });
    const to = h("input", { type: "date", class: "date-input", value: today });
    const body = h(
      "div",
      { class: "dlg-body" },
      h("p", {}, "期間内に作った計画の記録(入力、計画、手直し、確定、メモ)を、Excel で開ける CSV の ZIP で保存します。"),
      h("label", { class: "field" }, "計画を作った日", from, " 〜 ", to),
    );
    const ok = h("button", { class: "primary" }, "保存する");
    const cancel = h("button", {}, "やめる");
    const dlg = this.dialog("記録を出力する(CSV)", body, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      if (!from.value || !to.value) {
        this.toast("期間を入れてください", "error");
        return;
      }
      if (from.value > to.value) {
        this.toast("期間の始まりが終わりより後になっています", "error");
        return;
      }
      ok.disabled = true;
      ok.textContent = "作っています…";
      try {
        const blob = await this.api.exportRecords(from.value, to.value);
        const url = URL.createObjectURL(blob);
        const a = h("a", { href: url, download: `ppos_records_${from.value}_${to.value}.zip` });
        document.body.append(a);
        a.click();
        a.remove();
        window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
        dlg.close();
        this.toast("記録を保存しました");
      } catch (e) {
        dlg.close();
        await this.handleError(e);
      }
    });
  }

  private openConfirmDialog(): void {
    if (!this.plan) return;
    const plan = this.plan;
    const note = h("textarea", { rows: "2", placeholder: "メモ(任意)", maxlength: "2000" });
    const ev = plan.evaluation;
    const body = h(
      "div",
      { class: "dlg-body" },
      h("p", {}, `版 ${plan.version} を採用した計画として確定します。確定は取り消せません(直すときは計画を作り直します)。`),
      h(
        "ul",
        {},
        h("li", {}, `湯入れ ${ev.pour_count} 回、余り ${pct(ev.remainder_rate)}`),
        h("li", { class: cls(ev.late_order_count > 0 && "late") }, `遅れる受注 ${ev.late_order_count} 件(最大 ${ev.max_late_days} 日)`),
        h("li", { class: cls(plan.unassigned.length > 0 && "late") }, `計画に入らない部品 ${plan.unassigned.length} 件`),
      ),
      h("label", { class: "field col" }, "メモ", note),
    );
    const ok = h("button", { class: "primary" }, "確定する");
    const cancel = h("button", {}, "やめる");
    const dlg = this.dialog("計画を確定する", body, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      ok.disabled = true;
      try {
        await this.api.confirmPlan(plan.id, note.value.trim() || null);
        dlg.close();
        this.undoStack = [];
        await this.refreshAll();
        this.toast("計画を確定しました");
      } catch (e) {
        dlg.close();
        await this.handleError(e);
      }
    });
  }

  private openDayDialog(date: string): void {
    const day = this.days.get(date);
    if (!day) return;
    const working = h("input", { type: "checkbox", checked: day.is_available });
    const count = h("input", {
      type: "number",
      min: "1",
      max: "10",
      value: day.override?.pour_count ? String(day.override.pour_count) : "",
      placeholder: "既定",
      class: "qty-input",
    });
    const reason = h("input", { type: "text", maxlength: "200", value: day.override?.reason ?? "", placeholder: "例: 造型、仕上げ、繁忙期のため土曜稼働" });
    const defaultText = day.default_working ? "既定: 稼働日" : `既定: 休み${day.holiday_name ? `(${day.holiday_name})` : ""}`;
    const body = h(
      "div",
      { class: "dlg-body" },
      h("p", { class: "muted" }, defaultText),
      h("label", { class: "field" }, working, " この日に湯入れする(外すとブロック)"),
      h("label", { class: "field" }, "湯入れ回数", count, h("span", { class: "muted" }, " 空欄なら既定の回数")),
      h("label", { class: "field col" }, "理由", reason),
      h(
        "p",
        { class: "muted" },
        "変えた日は、これから作る計画と「↻ 再計算」で使われます。表示中の計画の手直しは、計画を作ったときのカレンダーで確かめるため、増やした枠に置いても「直すところ」に出ます。",
      ),
    );
    const save = h("button", { class: "primary" }, "保存");
    const reset = h("button", { disabled: !day.override }, "既定に戻す");
    const cancel = h("button", {}, "やめる");
    const dlg = this.dialog(`${shortDateLabel(date)} の予定`, body, [reset, cancel, save]);
    cancel.addEventListener("click", () => dlg.close());
    reset.addEventListener("click", async () => {
      try {
        await this.api.clearCalendarOverride(date);
        dlg.close();
        await this.refreshAll();
      } catch (e) {
        dlg.close();
        await this.handleError(e);
      }
    });
    save.addEventListener("click", async () => {
      const n = count.value.trim() === "" ? null : Number(count.value);
      try {
        await this.api.setCalendarOverride(date, { is_working: working.checked, pour_count: working.checked ? n : null, reason: reason.value.trim() || null });
        dlg.close();
        await this.refreshAll();
      } catch (e) {
        dlg.close();
        await this.handleError(e);
      }
    });
  }
}
