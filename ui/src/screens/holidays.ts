// 祝日(F8): 年ごとの祝日の確認、追加(1 日か、夏季休業・年末年始のような続いた休み)、名前の変更、削除。
// 既定のカレンダーは「月〜金で祝日でない日 = 稼働」。ここで変えた祝日は、これから作る計画・再計算と
// カレンダーの既定に使われる。作った計画は、作ったときの祝日の写し(calendar_snapshot)のままで変わらない。
// 1 日だけ稼働・休みにするのは祝日ではなく、計画カレンダーの日付から(PUT /calendar/{date})。
import type { Holiday } from "../api.js";
import { isoWeekday, weekdayLabel } from "../dates.js";
import { clear, cls, h } from "../dom.js";
import { HOLIDAY_YEAR_MAX, HOLIDAY_YEAR_MIN, MAX_HOLIDAY_SPAN_DAYS, parseHolidayForm } from "../forms.js";
import type { Screen, ScreenContext } from "../shell.js";
import { apiFieldErrors, errorMessage, field, localToday, openDialog, showFieldErrors, textInput } from "../ui.js";

/** 同梱している国民の祝日の最後の年(db/migrations/0002) */
export const BUILTIN_LAST_YEAR = 2027;

function dateLabel(iso: string): string {
  return `${iso}(${weekdayLabel(iso)})`;
}

function isWeekend(iso: string): boolean {
  return isoWeekday(iso) >= 6;
}

export class HolidaysScreen implements Screen {
  private year: number;
  private items: Holiday[] = [];
  /** 直前に追加・変更した日(一覧で目立たせる) */
  private touched = new Set<string>();
  private readonly listHost = h("div", { class: "list-host" });

  constructor(
    private readonly ctx: ScreenContext,
    private readonly mount: HTMLElement,
  ) {
    const y = Number(localToday().slice(0, 4));
    this.year = Math.min(Math.max(y, HOLIDAY_YEAR_MIN), HOLIDAY_YEAR_MAX);
  }

  async start(): Promise<void> {
    await this.reload();
    this.render();
  }

  private async reload(): Promise<void> {
    this.items = (await this.ctx.api.listHolidays(this.year)).items;
  }

  private async goYear(y: number): Promise<void> {
    if (y < HOLIDAY_YEAR_MIN || y > HOLIDAY_YEAR_MAX) return;
    this.year = y;
    this.touched.clear();
    try {
      await this.reload();
      this.renderListOnly();
    } catch (e) {
      this.ctx.toast.show(errorMessage(e), "error");
    }
  }

  private renderListOnly(): void {
    clear(this.listHost);
    this.listHost.append(this.renderList());
  }

  private render(): void {
    this.renderListOnly();
    clear(this.mount);
    this.mount.append(
      h(
        "header",
        { class: "screen-head" },
        h(
          "div",
          {},
          h("h1", {}, "祝日"),
          h(
            "p",
            { class: "muted" },
            "土日と、ここにある日は休み(湯入れしない日)になります。夏季休業や年末年始など会社の休みも入れられます。変えた祝日はこれから作る計画と再計算から使い、作った計画は変わりません。",
          ),
        ),
      ),
      h("div", { class: "two-col" }, this.listHost, this.renderAdd()),
    );
  }

  // ---- 一覧 ----

  private renderList(): HTMLElement {
    const prev = h("button", { class: "small", "aria-label": "前の年", disabled: this.year <= HOLIDAY_YEAR_MIN }, "◀");
    const next = h("button", { class: "small", "aria-label": "次の年", disabled: this.year >= HOLIDAY_YEAR_MAX }, "▶");
    prev.addEventListener("click", () => void this.goYear(this.year - 1));
    next.addEventListener("click", () => void this.goYear(this.year + 1));
    const weekdays = this.items.filter((x) => !isWeekend(x.date)).length;
    const hasBuiltin = this.items.some((x) => x.is_builtin);
    return h(
      "section",
      { class: "card" },
      h("div", { class: "year-nav" }, prev, h("h2", {}, `${this.year} 年の祝日`), next),
      !hasBuiltin &&
        h(
          "div",
          { class: "alert warn" },
          this.year > BUILTIN_LAST_YEAR
            ? `${this.year} 年の国民の祝日は入っていません(同梱は ${BUILTIN_LAST_YEAR} 年まで)。内閣府「国民の祝日について」を見て、右の欄から追加してください。`
            : "この年の国民の祝日が入っていません。右の欄から追加してください。",
        ),
      this.items.length === 0
        ? h("p", { class: "empty" }, "この年の祝日はまだありません。")
        : h(
            "div",
            { class: "table-scroll tall" },
            h(
              "table",
              { class: "list data" },
              h("thead", {}, h("tr", {}, h("th", {}, "日付"), h("th", {}, "名前"), h("th", {}, "種類"), h("th", {}, ""))),
              h("tbody", {}, ...this.items.map((x) => this.renderRow(x))),
            ),
          ),
      this.items.length > 0 && h("p", { class: "muted" }, `${this.items.length} 日(うち平日 ${weekdays} 日。土日の祝日はもともと休みなので、稼働日の数は変わりません)`),
    );
  }

  private renderRow(x: Holiday): HTMLElement {
    return h(
      "tr",
      { class: cls(this.touched.has(x.date) && "just-added", isWeekend(x.date) && "inactive") },
      h("td", { class: "num-date" }, dateLabel(x.date)),
      h("td", {}, x.name),
      h("td", {}, x.is_builtin ? h("span", { class: "tag" }, "同梱") : h("span", { class: "tag on" }, "追加")),
      h(
        "td",
        { class: "row-actions" },
        h("button", { class: "small", onclick: () => this.openRename(x) }, "名前を変える"),
        h("button", { class: "small", onclick: () => this.openDelete(x) }, "削除"),
      ),
    );
  }

  // ---- 追加 ----

  private renderAdd(): HTMLElement {
    const from = h("input", { type: "date", class: "date-input", min: `${HOLIDAY_YEAR_MIN}-01-01`, max: `${HOLIDAY_YEAR_MAX}-12-31` });
    const to = h("input", { type: "date", class: "date-input", min: `${HOLIDAY_YEAR_MIN}-01-01`, max: `${HOLIDAY_YEAR_MAX}-12-31` });
    const name = textInput("", { maxlength: "100", placeholder: "例: 夏季休業", autocomplete: "off" });
    const other = h("p", { class: "error-text" });
    const add = h("button", { class: "primary" }, "追加");
    const form = h(
      "section",
      { class: "card form" },
      h("h2", {}, "祝日・休みを追加"),
      field("日付", "date", from),
      field("終わりの日(任意)", "to", to, `続いた休み(例: 8/13〜8/16)は終わりの日も入れると、まとめて入ります(${MAX_HOLIDAY_SPAN_DAYS} 日まで)`),
      field("名前", "name", name, "カレンダーの日付の下に出ます"),
      other,
      h("div", { class: "form-actions" }, add),
      h(
        "p",
        { class: "muted" },
        "1 日だけ稼働にする・休みにする(土曜に動かす、設備の点検で止めるなど)ときは、祝日ではなく計画カレンダーの日付の見出しから変えてください。",
      ),
    );
    add.addEventListener("click", async () => {
      const r = parseHolidayForm({ from: from.value, to: to.value, name: name.value });
      if (!r.ok) {
        showFieldErrors(form, r.errors, other);
        return;
      }
      showFieldErrors(form, {}, other);
      add.disabled = true;
      try {
        const existing = await this.existingIn(r.value.dates);
        if (existing.length > 0) this.confirmOverwrite(r.value.dates, r.value.name, existing, form, other);
        else await this.addDates(r.value.dates, r.value.name, form, other);
      } catch (e) {
        other.textContent = errorMessage(e);
      } finally {
        add.disabled = false;
      }
    });
    return form;
  }

  /** dates のうち、すでに祝日の日 */
  private async existingIn(dates: string[]): Promise<Holiday[]> {
    const years = [...new Set(dates.map((d) => Number(d.slice(0, 4))))];
    const lists = await Promise.all(years.map((y) => (y === this.year ? Promise.resolve({ items: this.items }) : this.ctx.api.listHolidays(y))));
    const want = new Set(dates);
    return lists.flatMap((l) => l.items).filter((x) => want.has(x.date));
  }

  private confirmOverwrite(dates: string[], name: string, existing: Holiday[], form: HTMLElement, other: HTMLElement): void {
    const body = h(
      "div",
      { class: "dlg-body" },
      h("p", {}, `次の ${existing.length} 日はすでに祝日です。名前を「${name}」に変えます。`),
      h("ul", { class: "paste-errors" }, ...existing.map((x) => h("li", {}, `${dateLabel(x.date)} ${x.name}`))),
    );
    const ok = h("button", { class: "primary" }, dates.length === 1 ? "名前を変える" : `${dates.length} 日を登録する`);
    const cancel = h("button", {}, "やめる");
    const dlg = openDialog("すでに祝日の日があります", body, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      ok.disabled = true;
      dlg.close();
      await this.addDates(dates, name, form, other);
    });
  }

  /** 1 日ずつ登録する(アプリ API は 1 日ごと)。失敗した日はその理由を出し、残りは続ける */
  private async addDates(dates: string[], name: string, form: HTMLElement, other: HTMLElement): Promise<void> {
    const failed: string[] = [];
    let fieldErrors: Record<string, string> = {};
    for (const d of dates) {
      try {
        await this.ctx.api.upsertHoliday(d, name);
      } catch (e) {
        const fe = apiFieldErrors(e);
        if (Object.keys(fe).length > 0) fieldErrors = fe;
        failed.push(`${d}: ${errorMessage(e)}`);
      }
    }
    const done = dates.length - failed.length;
    if (failed.length > 0) {
      showFieldErrors(form, fieldErrors, other);
      other.textContent = [other.textContent, `登録できなかった日があります(${failed.length} 日)。${failed.join("、")}`].filter(Boolean).join(" ");
    }
    if (done === 0) return;
    this.ctx.toast.show(done === 1 ? `${dates[0]} を祝日にしました` : `${done} 日を祝日にしました`);
    this.touched = new Set(dates);
    const firstYear = Number((dates[0] as string).slice(0, 4));
    if (firstYear !== this.year) this.year = firstYear;
    try {
      await this.reload();
      // 全部入ったらフォームを空にする。失敗があればフォームとエラーを残し、一覧だけ入れ替える
      if (failed.length === 0) this.render();
      else this.renderListOnly();
    } catch (e) {
      this.ctx.toast.show(errorMessage(e), "error");
    }
  }

  // ---- 名前の変更・削除 ----

  private openRename(x: Holiday): void {
    const name = textInput(x.name, { maxlength: "100", autocomplete: "off" });
    const other = h("p", { class: "error-text" });
    const form = h("div", { class: "dlg-body form" }, h("p", {}, dateLabel(x.date)), field("名前", "name", name), other);
    const ok = h("button", { class: "primary" }, "保存");
    const cancel = h("button", {}, "やめる");
    const dlg = openDialog("祝日の名前を変える", form, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      const r = parseHolidayForm({ from: x.date, name: name.value });
      if (!r.ok) {
        showFieldErrors(form, r.errors, other);
        return;
      }
      ok.disabled = true;
      try {
        await this.ctx.api.upsertHoliday(x.date, r.value.name);
        dlg.close();
        this.ctx.toast.show("名前を変えました");
        this.touched = new Set([x.date]);
        await this.reload();
        this.render();
      } catch (e) {
        ok.disabled = false;
        const fe = apiFieldErrors(e);
        showFieldErrors(form, fe, other);
        if (Object.keys(fe).length === 0) other.textContent = errorMessage(e);
      }
    });
  }

  private openDelete(x: Holiday): void {
    const effect = isWeekend(x.date)
      ? "土日なので、消しても休みのままです。"
      : "消すと、この日は稼働日(湯入れする日)になります。";
    const body = h(
      "div",
      { class: "dlg-body" },
      h("p", {}, `${dateLabel(x.date)} ${x.name} を祝日から消します。${effect}`),
      x.is_builtin &&
        h(
          "p",
          { class: "muted" },
          "同梱の国民の祝日です。この日だけ工場を動かすなら、消さずに計画カレンダーの日付から「稼働」にする方法もあります(祝日の名前は残ります)。",
        ),
      h("p", { class: "muted" }, "作った計画は変わりません。これから作る計画と再計算から使います。"),
    );
    const other = h("p", { class: "error-text" });
    body.append(other);
    const ok = h("button", { class: "danger" }, "削除する");
    const cancel = h("button", {}, "やめる");
    const dlg = openDialog("祝日を消す", body, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      ok.disabled = true;
      try {
        await this.ctx.api.deleteHoliday(x.date);
        dlg.close();
        this.ctx.toast.show(`${x.date} を祝日から消しました`);
        this.touched.clear();
        await this.reload();
        this.render();
      } catch (e) {
        ok.disabled = false;
        other.textContent = errorMessage(e);
      }
    });
  }
}
