// 入力画面で共通に使う部品(お知らせ、ダイアログ、入力欄とエラー表示、API のエラーの出し方)。
import { ApiError } from "./api.js";
import { h } from "./dom.js";
import type { FieldErrors } from "./forms.js";

/** 画面下のお知らせ(4 秒で消える) */
export class Toaster {
  readonly el: HTMLElement;
  constructor() {
    this.el = h("div", { class: "toast", role: "status", "aria-live": "polite" });
  }
  show(msg: string, kind: "info" | "error" = "info"): void {
    this.el.textContent = msg;
    this.el.className = kind === "error" ? "toast show error" : "toast show";
    window.setTimeout(() => {
      if (this.el.textContent === msg) this.el.className = "toast";
    }, 4000);
  }
}

export function openDialog(title: string, body: HTMLElement, actions: HTMLElement[], wide = false): HTMLDialogElement {
  const dlg = h("dialog", { class: wide ? "dlg wide" : "dlg" }, h("h3", {}, title), body, h("div", { class: "dlg-actions" }, ...actions));
  dlg.addEventListener("close", () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  return dlg;
}

/** 画面に出すエラー文(API のエラーはそのまま、つながらないときは決まった文) */
export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) return e.message;
  console.error(e);
  return "ローカルサーバーに接続できません。サーバーが動いているか確かめてください。";
}

/** API の VALIDATION_ERROR の fields を、項目名 → エラー文にする */
export function apiFieldErrors(e: unknown): FieldErrors {
  const out: FieldErrors = {};
  if (e instanceof ApiError) for (const f of e.body.error.fields ?? []) out[f.field] = f.message;
  return out;
}

/** 入力欄 1 つ(見出し、入力、補足、エラー)。name は API の項目名(エラーを出す場所の目印) */
export function field(label: string, name: string, input: HTMLElement, hint?: string): HTMLElement {
  return h(
    "label",
    { class: "ff", "data-field": name },
    h("span", { class: "ff-label" }, label),
    input,
    hint ? h("span", { class: "ff-hint" }, hint) : null,
    h("span", { class: "ff-error", role: "alert" }),
  );
}

/** フォームの中のエラー表示を入れ替える。fields に無い項目のエラーは other に出す */
export function showFieldErrors(form: HTMLElement, errors: FieldErrors, other?: HTMLElement): void {
  const rest: string[] = [];
  form.querySelectorAll<HTMLElement>("[data-field]").forEach((el) => {
    el.classList.remove("has-error");
    const slot = el.querySelector<HTMLElement>(".ff-error");
    if (slot) slot.textContent = "";
  });
  for (const [name, msg] of Object.entries(errors)) {
    const el = form.querySelector<HTMLElement>(`[data-field="${name}"]`);
    const slot = el?.querySelector<HTMLElement>(".ff-error");
    if (el && slot) {
      el.classList.add("has-error");
      slot.textContent = msg;
    } else rest.push(msg);
  }
  if (other) other.textContent = rest.join("、");
}

export function textInput(value = "", attrs: Record<string, string> = {}): HTMLInputElement {
  return h("input", { type: "text", value, ...attrs });
}

/** 端末の暦日(YYYY-MM-DD)。toISOString は UTC なので使わない */
export function localToday(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** 日時(ISO)を「2026-12-07 14:05」の形にする */
export function dateTimeLabel(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const p = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
