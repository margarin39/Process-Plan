// 部品(F1 部品マスタ)の一覧・追加・編集・無効化。
// 部品を編集しても、過去の計画の記録(その時点の写し)は変わらない(アプリ API の契約)。
import type { Part, PartInput, PartPatch } from "../api.js";
import { clear, cls, h } from "../dom.js";
import { kg } from "../format.js";
import { parsePartForm, partsFromPaste } from "../forms.js";
import type { Screen, ScreenContext } from "../shell.js";
import { apiFieldErrors, errorMessage, field, openDialog, showFieldErrors, textInput } from "../ui.js";
import { openPasteDialog } from "./paste.js";

export class PartsScreen implements Screen {
  private parts: Part[] = [];
  private total = 0;
  private q = "";
  private includeInactive = false;
  private capacityKg: number | undefined;
  private readonly list: HTMLElement;

  constructor(
    private readonly ctx: ScreenContext,
    private readonly mount: HTMLElement,
  ) {
    this.list = h("div", { class: "list-wrap" });
  }

  async start(): Promise<void> {
    const settings = await this.ctx.api.getPlantSettings();
    this.capacityKg = settings.pour_capacity_kg;
    await this.reload();
    this.render();
  }

  private async reload(): Promise<void> {
    const page = await this.ctx.api.listParts({ q: this.q || undefined, includeInactive: this.includeInactive, limit: 500 });
    this.parts = page.items;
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
    const search = h("input", { type: "search", class: "search", placeholder: "部品コードか名前で探す", value: this.q, "aria-label": "部品を探す" });
    let timer: number | undefined;
    search.addEventListener("input", () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        this.q = search.value.trim();
        void this.refresh();
      }, 250);
    });
    const inactive = h("input", { type: "checkbox", checked: this.includeInactive });
    inactive.addEventListener("change", () => {
      this.includeInactive = inactive.checked;
      void this.refresh();
    });
    this.mount.append(
      h(
        "header",
        { class: "screen-head" },
        h("div", {}, h("h1", {}, "部品"), h("p", { class: "muted" }, "受注で使う部品と、1個あたりのアルミの重さ(kg)を登録します。")),
        h(
          "div",
          { class: "actions" },
          h("button", { onclick: () => this.openPaste() }, "Excel から貼り付け"),
          h("button", { class: "primary", onclick: () => this.openForm(null) }, "＋ 部品を追加"),
        ),
      ),
      h("div", { class: "filters" }, search, h("label", { class: "field" }, inactive, "無効にした部品も出す")),
      this.list,
    );
    this.renderList();
  }

  private renderList(): void {
    clear(this.list);
    if (this.parts.length === 0) {
      this.list.append(
        h("p", { class: "empty" }, this.q ? "当てはまる部品がありません。" : "部品がまだありません。「＋ 部品を追加」か「Excel から貼り付け」で登録してください。"),
      );
      return;
    }
    const table = h(
      "table",
      { class: "list data" },
      h(
        "thead",
        {},
        h("tr", {}, h("th", {}, "部品コード"), h("th", {}, "名前"), h("th", { class: "num" }, "重さ(1個)"), h("th", {}, "メモ"), h("th", {}, "状態"), h("th", {}, "")),
      ),
    );
    const tbody = h("tbody", {});
    for (const p of this.parts) {
      tbody.append(
        h(
          "tr",
          { class: cls(!p.is_active && "inactive") },
          h("td", { class: "code" }, p.code),
          h("td", {}, p.name),
          h("td", { class: "num" }, kg(p.weight_kg, 3)),
          h("td", { class: "note-cell", title: p.note ?? "" }, p.note ?? ""),
          h("td", {}, p.is_active ? "使用中" : h("span", { class: "tag" }, "無効")),
          h(
            "td",
            { class: "row-actions" },
            h("button", { class: "small", onclick: () => this.openForm(p) }, "編集"),
            p.is_active
              ? h("button", { class: "small", onclick: () => this.openDelete(p) }, "削除")
              : h("button", { class: "small", onclick: () => void this.reactivate(p) }, "有効に戻す"),
          ),
        ),
      );
    }
    table.append(tbody);
    this.list.append(table);
    if (this.total > this.parts.length) this.list.append(h("p", { class: "muted" }, `全 ${this.total} 件のうち ${this.parts.length} 件を表示しています。探す欄で絞り込んでください。`));
    else this.list.append(h("p", { class: "muted" }, `${this.total} 件`));
  }

  private openForm(part: Part | null): void {
    const code = textInput(part?.code ?? "", { maxlength: "64", autocomplete: "off" });
    const name = textInput(part?.name ?? "", { maxlength: "200", autocomplete: "off" });
    const weight = textInput(part ? String(part.weight_kg) : "", { inputmode: "decimal", class: "num-input", autocomplete: "off" });
    const note = h("textarea", { rows: "2", maxlength: "2000" }, part?.note ?? "");
    const other = h("p", { class: "error-text" });
    const form = h(
      "div",
      { class: "dlg-body form" },
      field("部品コード", "code", code, "半角の英数字と . _ -"),
      field("名前", "name", name),
      field("重さ(1個あたりのアルミ、kg)", "weight_kg", weight, `小数 3 桁(g)まで。湯入れ1回の量${this.capacityKg ? `(${this.capacityKg}kg)` : ""}以下`),
      field("メモ", "note", note),
      part ? h("p", { class: "muted" }, "直しても、これまでに作った計画の記録は変わりません。") : null,
      other,
    );
    const ok = h("button", { class: "primary" }, part ? "保存" : "追加");
    const cancel = h("button", {}, "やめる");
    const dlg = openDialog(part ? `部品 ${part.code} を直す` : "部品を追加する", form, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    code.focus();
    ok.addEventListener("click", async () => {
      const r = parsePartForm({ code: code.value, name: name.value, weightKg: weight.value, note: note.value }, this.capacityKg);
      if (!r.ok) {
        showFieldErrors(form, r.errors, other);
        return;
      }
      ok.disabled = true;
      try {
        if (part) await this.ctx.api.updatePart(part.id, diffPart(part, r.value));
        else await this.ctx.api.createPart(r.value);
        dlg.close();
        this.ctx.toast.show(part ? `部品 ${r.value.code} を直しました` : `部品 ${r.value.code} を追加しました`);
        await this.refresh();
      } catch (e) {
        ok.disabled = false;
        showFieldErrors(form, apiFieldErrors(e), other);
        if (Object.keys(apiFieldErrors(e)).length === 0) other.textContent = errorMessage(e);
      }
    });
  }

  private openDelete(p: Part): void {
    const body = h(
      "div",
      { class: "dlg-body" },
      h("p", {}, `部品 ${p.code}(${p.name})を削除します。`),
      h("p", { class: "muted" }, "受注で使っている部品は、削除せずに「無効」にします(これからの受注で選べなくなります。あとで有効に戻せます)。"),
    );
    const ok = h("button", { class: "danger" }, "削除する");
    const cancel = h("button", {}, "やめる");
    const dlg = openDialog("部品を削除する", body, [cancel, ok]);
    cancel.addEventListener("click", () => dlg.close());
    ok.addEventListener("click", async () => {
      ok.disabled = true;
      try {
        await this.ctx.api.deletePart(p.id);
        dlg.close();
        this.ctx.toast.show(`部品 ${p.code} を削除(または無効に)しました`);
        await this.refresh();
      } catch (e) {
        dlg.close();
        this.ctx.toast.show(errorMessage(e), "error");
      }
    });
  }

  private async reactivate(p: Part): Promise<void> {
    try {
      await this.ctx.api.updatePart(p.id, { is_active: true });
      this.ctx.toast.show(`部品 ${p.code} を有効に戻しました`);
      await this.refresh();
    } catch (e) {
      this.ctx.toast.show(errorMessage(e), "error");
    }
  }

  private openPaste(): void {
    openPasteDialog<PartInput>({
      title: "部品を Excel から貼り付ける",
      columns: "部品コード / 名前 / 重さ(kg、1個) / メモ(任意)",
      example: "B0039\tブラケット\t1.120\nB0058\tハウジング\t4.96",
      parse: (text) => partsFromPaste(text, this.capacityKg),
      create: (v) => this.ctx.api.createPart(v),
      done: () => void this.refresh(),
    });
  }
}

/** 変えた項目だけを送る(PartPatch は 1 項目以上) */
export function diffPart(before: Part, after: PartInput): PartPatch {
  const patch: PartPatch = {};
  if (after.code !== before.code) patch.code = after.code;
  if (after.name !== before.name) patch.name = after.name;
  if (after.weight_kg !== before.weight_kg) patch.weight_kg = after.weight_kg;
  if ((after.note ?? null) !== before.note) patch.note = after.note ?? null;
  if (Object.keys(patch).length === 0) patch.name = after.name; // 変更なしでも 422 にしない
  return patch;
}
