// 画面の切り替え(上のメニューと、URL の # で選ぶ画面)。
//   (なし) / #/calendar  計画のカレンダー(?plan=<id> で計画を選ぶ)
//   #/plans/new           計画を作る(F2)
//   #/orders              受注(F1)
//   #/parts               部品(F1)
//   #/settings            湯入れ条件・単価・損失率(F9)
//   #/holidays            祝日(F8)
import type { Api } from "./api.js";
import { CalendarApp } from "./app.js";
import { clear, cls, h } from "./dom.js";
import { NewPlanScreen } from "./screens/newPlan.js";
import { OrdersScreen } from "./screens/orders.js";
import { HolidaysScreen } from "./screens/holidays.js";
import { PartsScreen } from "./screens/parts.js";
import { SettingsScreen } from "./screens/settings.js";
import { errorMessage, Toaster } from "./ui.js";

export type Route = "calendar" | "new-plan" | "orders" | "parts" | "settings" | "holidays";

const ROUTES: { route: Route; hash: string; label: string }[] = [
  { route: "calendar", hash: "#/calendar", label: "計画カレンダー" },
  { route: "new-plan", hash: "#/plans/new", label: "計画を作る" },
  { route: "orders", hash: "#/orders", label: "受注" },
  { route: "parts", hash: "#/parts", label: "部品" },
  { route: "settings", hash: "#/settings", label: "設定" },
  { route: "holidays", hash: "#/holidays", label: "祝日" },
];

export function routeFromHash(hash: string): Route {
  const path = hash.replace(/^#/, "").split("?")[0] ?? "";
  return ROUTES.find((r) => r.hash === `#${path}`)?.route ?? "calendar";
}

export function hashFor(route: Route): string {
  return ROUTES.find((r) => r.route === route)?.hash ?? "#/calendar";
}

/** 画面どうしで使う道具 */
export interface ScreenContext {
  readonly api: Api;
  readonly toast: Toaster;
  /** 画面を切り替える。planId を渡すとカレンダーでその計画を開く */
  go(route: Route, planId?: number): void;
}

export interface Screen {
  start(): Promise<void>;
}

export class Shell implements ScreenContext {
  readonly toast = new Toaster();
  private readonly nav: HTMLElement;
  private readonly page: HTMLElement;
  private seq = 0;

  constructor(
    readonly api: Api,
    private readonly mount: HTMLElement,
  ) {
    this.nav = h("nav", { class: "nav", "aria-label": "画面" });
    this.page = h("div", { class: "page" });
    clear(mount);
    mount.classList.add("shell");
    mount.append(this.nav, this.page, this.toast.el);
    window.addEventListener("hashchange", () => void this.show());
    window.addEventListener("popstate", () => void this.show());
  }

  go(route: Route, planId?: number): void {
    const url = new URL(location.href);
    if (planId !== undefined) url.searchParams.set("plan", String(planId));
    url.hash = hashFor(route);
    history.pushState(null, "", url.toString());
    void this.show();
  }

  async show(): Promise<void> {
    const route = routeFromHash(location.hash);
    const seq = ++this.seq;
    this.renderNav(route);
    clear(this.page);
    this.page.append(h("p", { class: "boot" }, "読み込んでいます…"));
    try {
      const screen = await this.screenFor(route);
      if (seq !== this.seq) return; // 読み込み中に別の画面へ移った
      if (screen) await screen.start();
    } catch (e) {
      if (seq !== this.seq) return;
      clear(this.page);
      this.page.append(h("p", { class: "boot error-text" }, errorMessage(e)));
    }
  }

  private renderNav(current: Route): void {
    clear(this.nav);
    this.nav.append(h("strong", { class: "brand" }, "ProcessPlanningOS"));
    for (const r of ROUTES) {
      this.nav.append(
        h("a", { href: r.hash, class: cls("nav-link", r.route === current && "on"), "aria-current": r.route === current ? "page" : null }, r.label),
      );
    }
    if (this.api.isMock) this.nav.append(h("span", { class: "mock-badge", title: "アプリ API の代わりにダミーデータで動いています" }, "モック表示"));
  }

  private async screenFor(route: Route): Promise<Screen | null> {
    const ctx: ScreenContext = this;
    const mount = h("div", { class: "screen" });
    const swap = () => {
      clear(this.page);
      this.page.append(mount);
    };
    switch (route) {
      case "new-plan":
        swap();
        return new NewPlanScreen(ctx, mount);
      case "orders":
        swap();
        return new OrdersScreen(ctx, mount);
      case "parts":
        swap();
        return new PartsScreen(ctx, mount);
      case "settings":
        swap();
        return new SettingsScreen(ctx, mount);
      case "holidays":
        swap();
        return new HolidaysScreen(ctx, mount);
      case "calendar": {
        let planId = Number(new URLSearchParams(location.search).get("plan"));
        if (!Number.isInteger(planId) || planId <= 0) {
          const plans = await this.api.listPlans(1, 0);
          const first = plans.items[0];
          if (!first) {
            clear(this.page);
            this.page.append(this.renderNoPlan());
            return null;
          }
          planId = first.id;
        }
        swap();
        mount.classList.add("screen-calendar");
        return new CalendarApp(this.api, planId, mount);
      }
    }
  }

  private renderNoPlan(): HTMLElement {
    return h(
      "section",
      { class: "empty-state" },
      h("h2", {}, "まだ計画がありません"),
      h("p", {}, "部品と受注を登録してから、計画を作ってください。"),
      h(
        "ol",
        {},
        h("li", {}, h("a", { href: hashFor("parts") }, "部品"), " を登録する(コード・名前・1個の重さ)"),
        h("li", {}, h("a", { href: hashFor("orders") }, "受注"), " を登録する(部品・数・納期)"),
        h("li", {}, h("a", { href: hashFor("settings") }, "設定"), " で湯入れ条件と単価・損失率、", h("a", { href: hashFor("holidays") }, "祝日"), " で会社の休みを確かめる"),
        h("li", {}, h("a", { href: hashFor("new-plan") }, "計画を作る")),
      ),
    );
  }
}
