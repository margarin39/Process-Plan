// Excel の表を貼り付けて、まとめて登録するダイアログ(部品・受注で共通)。
// 1 行ずつアプリ API に送り、失敗した行は理由(アプリ層のメッセージ)を行番号つきで出す。
import { append, clear, h } from "../dom.js";
import type { PasteResult } from "../forms.js";
import { errorMessage, openDialog } from "../ui.js";

export interface PasteOptions<T> {
  title: string;
  /** 列の説明(例: 部品コード / 名前 / 重さ(kg) / メモ) */
  columns: string;
  example: string;
  parse(text: string): PasteResult<T>;
  create(value: T): Promise<unknown>;
  /** 登録が終わったら呼ぶ(一覧を読み直す) */
  done(created: number): void;
}

export function openPasteDialog<T>(opts: PasteOptions<T>): void {
  const area = h("textarea", { rows: "10", class: "paste-area", placeholder: opts.example, spellcheck: "false" });
  const report = h("div", { class: "paste-report", "aria-live": "polite" });
  const body = h(
    "div",
    { class: "dlg-body" },
    h("p", {}, "Excel で範囲をコピーして、下に貼り付けてください。1 行目が見出しなら飛ばします。"),
    h("p", { class: "muted" }, `列の順: ${opts.columns}`),
    area,
    report,
  );
  const check = h("button", {}, "読み取る");
  const ok = h("button", { class: "primary", disabled: true }, "登録する");
  const cancel = h("button", {}, "閉じる");
  const dlg = openDialog(opts.title, body, [cancel, check, ok], true);
  let parsed: PasteResult<T> | null = null;

  const showParsed = () => {
    parsed = opts.parse(area.value);
    clear(report);
    append(
      report,
      h("p", { class: parsed.rows.length > 0 ? "ok-text" : "muted" }, `登録できる行: ${parsed.rows.length} 件`),
      parsed.errors.length > 0 &&
        h(
          "div",
          { class: "alert warn" },
          h("strong", {}, `直す行: ${parsed.errors.length} 件(この行は登録しません)`),
          h("ul", { class: "paste-errors" }, ...parsed.errors.slice(0, 50).map((e) => h("li", {}, `${e.line} 行目: ${e.message}`))),
        ),
    );
    ok.disabled = parsed.rows.length === 0;
    ok.textContent = parsed.rows.length > 0 ? `${parsed.rows.length} 件を登録する` : "登録する";
  };
  check.addEventListener("click", showParsed);
  area.addEventListener("input", () => {
    parsed = null;
    ok.disabled = true;
    ok.textContent = "登録する";
  });
  cancel.addEventListener("click", () => dlg.close());
  ok.addEventListener("click", async () => {
    if (!parsed) showParsed();
    const rows = parsed?.rows ?? [];
    if (rows.length === 0) return;
    ok.disabled = check.disabled = cancel.disabled = area.disabled = true;
    const failed: string[] = [];
    let created = 0;
    for (const [i, r] of rows.entries()) {
      ok.textContent = `登録しています… ${i + 1}/${rows.length}`;
      try {
        await opts.create(r.value);
        created++;
      } catch (e) {
        failed.push(`${r.line} 行目: ${errorMessage(e)}`);
      }
    }
    cancel.disabled = false;
    cancel.textContent = "閉じる";
    ok.textContent = "登録しました";
    clear(report);
    append(
      report,
      h("p", { class: "ok-text" }, `${created} 件を登録しました。`),
      failed.length > 0 &&
        h("div", { class: "alert warn" }, h("strong", {}, `登録できなかった行: ${failed.length} 件`), h("ul", { class: "paste-errors" }, ...failed.map((f) => h("li", {}, f)))),
    );
    opts.done(created);
  });
}
