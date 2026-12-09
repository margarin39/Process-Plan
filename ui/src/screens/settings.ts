// 設定: 湯入れ条件(1回の量、余りの許容、1日の回数、再計算で固定する日数)と、F9 単価・損失率。
// どちらも変更は履歴として残り、これから作る計画から使う(作った計画は、作ったときの値の写しを持つ)。
// 湯入れ条件は不変条件 1(1回 116.4〜120kg)の値なので、保存の前に確認を出す(アプリ API の契約)。
import type { PlantSettings, PlantSettingsInput, Pricing } from "../api.js";
import { clear, h } from "../dom.js";
import { kg, pct } from "../format.js";
import { parsePlantForm, parsePricingForm, rateToPercentText } from "../forms.js";
import type { Screen, ScreenContext } from "../shell.js";
import { apiFieldErrors, dateTimeLabel, errorMessage, field, openDialog, showFieldErrors, textInput } from "../ui.js";

function yenPerKg(v: number | null): string {
  return v === null ? "未設定" : `${v.toLocaleString("ja-JP")} 円/kg`;
}

export class SettingsScreen implements Screen {
  private plant: PlantSettings | null = null;
  private pricing: { current: Pricing; history: Pricing[] } | null = null;

  constructor(
    private readonly ctx: ScreenContext,
    private readonly mount: HTMLElement,
  ) {}

  async start(): Promise<void> {
    await this.reload();
    this.render();
  }

  private async reload(): Promise<void> {
    const [plant, pricing] = await Promise.all([this.ctx.api.getPlantSettings(), this.ctx.api.getPricing()]);
    this.plant = plant;
    this.pricing = pricing;
  }

  private render(): void {
    clear(this.mount);
    this.mount.append(
      h(
        "header",
        { class: "screen-head" },
        h("div", {}, h("h1", {}, "設定"), h("p", { class: "muted" }, "変えた値は、これから作る計画と再計算から使います。作った計画の値は変わりません。祝日と会社の休みは ", h("a", { href: "#/holidays" }, "祝日"), " で変えます。")),
      ),
      h("div", { class: "cards" }, this.renderPlant(), this.renderPricing()),
    );
  }

  // ---- 湯入れ条件 ----

  private renderPlant(): HTMLElement {
    const s = this.plant as PlantSettings;
    const cap = textInput(String(s.pour_capacity_kg), { inputmode: "decimal", class: "num-input" });
    const tol = textInput(rateToPercentText(s.remainder_tolerance_rate), { inputmode: "decimal", class: "num-input" });
    const ppd = h("input", { type: "number", min: "1", max: "10", step: "1", value: String(s.default_pours_per_day), class: "num-input" });
    const fixed = h("input", { type: "number", min: "0", max: "10", step: "1", value: String(s.fixed_working_days), class: "num-input" });
    const note = h("textarea", { rows: "2", maxlength: "2000", placeholder: "変えた理由(任意)" });
    const other = h("p", { class: "error-text" });
    const save = h("button", { class: "primary" }, "湯入れ条件を保存");
    const form = h(
      "section",
      { class: "card form" },
      h("h2", {}, "湯入れ条件"),
      h(
        "dl",
        { class: "facts now" },
        h("dt", {}, "今の 1 回の範囲"),
        h("dd", {}, `${kg(s.min_fill_kg, 1)} 〜 ${kg(s.pour_capacity_kg, 1)}(余り ${pct(s.remainder_tolerance_rate)} 以内)`),
        h("dt", {}, "最後に変えた日時"),
        h("dd", {}, dateTimeLabel(s.updated_at)),
      ),
      field("1 回の湯入れの量(kg)", "pour_capacity_kg", cap, "るつぼ 1 回に入れるアルミの量"),
      field("余りの許容(%)", "remainder_tolerance_rate", tol, "3 なら 3%。1 回の量 × (1 − この率)が下限になります"),
      field("1 日の湯入れ回数(既定)", "default_pours_per_day", ppd, "日ごとの回数はカレンダーの日付から変えられます"),
      field("再計算で固定する直近の稼働日数", "fixed_working_days", fixed, "急な注文で再計算するとき、基準日から何稼働日ぶんを動かさないか(0〜10)"),
      field("メモ", "note", note),
      other,
      h("div", { class: "form-actions" }, save),
    );
    save.addEventListener("click", () => {
      const r = parsePlantForm({ capacityKg: cap.value, tolerancePct: tol.value, poursPerDay: ppd.value, fixedDays: fixed.value, note: note.value });
      if (!r.ok) {
        showFieldErrors(form, r.errors, other);
        return;
      }
      showFieldErrors(form, {}, other);
      this.confirmPlant(s, r.value, form, other);
    });
    return form;
  }

  private confirmPlant(before: PlantSettings, input: PlantSettingsInput, form: HTMLElement, other: HTMLElement): void {
    const row = (label: string, a: string, b: string) => h("tr", { class: a !== b ? "changed" : "" }, h("th", {}, label), h("td", {}, a), h("td", {}, b));
    const body = h(
      "div",
      { class: "dlg-body" },
      h("p", { class: "dlg-warn" }, "湯入れ条件は「1 回の湯入れは下限〜上限」という決まりの値です。変えると、これから作る計画と再計算の組み合わせが変わります。"),
      h(
        "table",
        { class: "list compare" },
        h("thead", {}, h("tr", {}, h("th", {}, ""), h("th", {}, "今"), h("th", {}, "変更後"))),
        h(
          "tbody",
          {},
          row("1 回の量", kg(before.pour_capacity_kg, 3), kg(input.pour_capacity_kg, 3)),
          row("余りの許容", pct(before.remainder_tolerance_rate, 2), pct(input.remainder_tolerance_rate, 2)),
          row("1 日の回数", `${before.default_pours_per_day} 回`, `${input.default_pours_per_day} 回`),
          row("固定する稼働日数", `${before.fixed_working_days} 日`, `${input.fixed_working_days ?? before.fixed_working_days} 日`),
        ),
      ),
      h("p", { class: "muted" }, "作った計画(確定したものも下書きも)は、作ったときの値のままです。"),
    );
    const ok = h("button", { class: "primary" }, "変更する");
    const cancel = h("button", {}, "やめる");
    const dlg = openDialog("湯入れ条件を変える", body, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      ok.disabled = true;
      try {
        await this.ctx.api.updatePlantSettings(input);
        dlg.close();
        this.ctx.toast.show("湯入れ条件を保存しました");
        await this.reload();
        this.render();
      } catch (e) {
        dlg.close();
        const fe = apiFieldErrors(e);
        showFieldErrors(form, fe, other);
        if (Object.keys(fe).length === 0) other.textContent = errorMessage(e);
      }
    });
  }

  // ---- 単価・損失率 ----

  private renderPricing(): HTMLElement {
    const p = this.pricing as { current: Pricing; history: Pricing[] };
    const cur = p.current;
    const price = textInput(cur.unit_price_yen_per_kg === null ? "" : String(cur.unit_price_yen_per_kg), { inputmode: "decimal", class: "num-input", placeholder: "未設定" });
    const loss = textInput(rateToPercentText(cur.remelt_loss_rate), { inputmode: "decimal", class: "num-input", placeholder: "未設定" });
    const note = h("textarea", { rows: "2", maxlength: "2000", placeholder: "出典や変えた理由(任意)" });
    const other = h("p", { class: "error-text" });
    const save = h("button", { class: "primary" }, "単価・損失率を保存");
    const unset = cur.unit_price_yen_per_kg === null || cur.remelt_loss_rate === null;
    const form = h(
      "section",
      { class: "card form" },
      h("h2", {}, "単価・損失率"),
      h("p", { class: "muted" }, "余りを再溶解するときの金額と損失額の計算に使います。わからなければ空欄(未設定)のままにしてください。金額は「未設定」と表示します。"),
      unset && h("div", { class: "alert warn" }, "単価か損失率が未設定のため、計画の損失額は「未設定」と出ます。"),
      field("アルミの単価(円/kg)", "unit_price_yen_per_kg", price, "小数 2 桁まで。空欄 = 未設定"),
      field("再溶解の損失率(%)", "remelt_loss_rate", loss, "4 なら 4%。空欄 = 未設定"),
      field("メモ", "note", note),
      other,
      h("div", { class: "form-actions" }, save),
      h("h3", {}, "これまでの値(新しい順)"),
      this.renderPricingHistory(p.history),
    );
    save.addEventListener("click", async () => {
      const r = parsePricingForm({ unitPrice: price.value, lossPct: loss.value, note: note.value });
      if (!r.ok) {
        showFieldErrors(form, r.errors, other);
        return;
      }
      save.disabled = true;
      try {
        await this.ctx.api.updatePricing(r.value);
        this.ctx.toast.show("単価・損失率を保存しました");
        await this.reload();
        this.render();
      } catch (e) {
        save.disabled = false;
        const fe = apiFieldErrors(e);
        showFieldErrors(form, fe, other);
        if (Object.keys(fe).length === 0) other.textContent = errorMessage(e);
      }
    });
    return form;
  }

  private renderPricingHistory(rows: Pricing[]): HTMLElement {
    if (rows.length === 0) return h("p", { class: "muted" }, "まだありません");
    return h(
      "table",
      { class: "list data" },
      h("thead", {}, h("tr", {}, h("th", {}, "日時"), h("th", { class: "num" }, "単価"), h("th", { class: "num" }, "損失率"), h("th", {}, "メモ"))),
      h(
        "tbody",
        {},
        ...rows.map((r, i) =>
          h(
            "tr",
            { class: i === 0 ? "current" : "" },
            h("td", {}, dateTimeLabel(r.created_at), i === 0 ? h("span", { class: "tag on" }, "今の値") : null),
            h("td", { class: "num" }, yenPerKg(r.unit_price_yen_per_kg)),
            h("td", { class: "num" }, r.remelt_loss_rate === null ? "未設定" : pct(r.remelt_loss_rate, 2)),
            h("td", { class: "note-cell", title: r.note ?? "" }, r.note ?? ""),
          ),
        ),
      ),
    );
  }
}
