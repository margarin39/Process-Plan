// 画面の入口。データはアプリ API(contracts/app-api/openapi.yaml)経由でのみ扱う。
// URL の ?mock=1 で、アプリ API の代わりにダミーデータのモックを使う(アプリ層ができるまでの開発用)。
// ?plan=<id> で表示する計画を選ぶ。省略すると一番新しい計画。
import { HttpApi, type Api } from "./api.js";
import { CalendarApp } from "./app.js";

async function createApi(params: URLSearchParams): Promise<Api> {
  if (params.has("mock")) {
    const [{ MockApi }, { FIXTURE }] = await Promise.all([import("./mock/mockApi.js"), import("./mock/fixture.js")]);
    return new MockApi(FIXTURE, { latencyMs: 80 });
  }
  return new HttpApi();
}

async function main(): Promise<void> {
  const mount = document.getElementById("app");
  const status = document.getElementById("status");
  if (!mount) return;
  const params = new URLSearchParams(location.search);
  try {
    const api = await createApi(params);
    await api.getHealth();
    let planId = Number(params.get("plan"));
    if (!Number.isInteger(planId) || planId <= 0) {
      const plans = await api.listPlans(1, 0);
      const first = plans.items[0];
      if (!first) {
        if (status) status.textContent = "まだ計画がありません。計画を作ってから開いてください。";
        return;
      }
      planId = first.id;
    }
    await new CalendarApp(api, planId, mount).start();
  } catch (e) {
    console.error(e);
    if (status) status.textContent = "ローカルサーバーに接続できません。サーバーが動いているか確かめてください。";
  }
}

void main();
