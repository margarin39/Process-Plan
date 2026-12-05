// 骨組み。画面の本体は UI 担当が作る。データはアプリ API(contracts/app-api/openapi.yaml)経由でのみ扱う。
import { getHealth } from "./api.js";

const el = document.getElementById("status");
getHealth()
  .then((h) => {
    if (el) el.textContent = `接続しました(アプリ ${h.app_version} / API ${h.api_version})`;
  })
  .catch(() => {
    if (el) el.textContent = "ローカルサーバーに接続できません";
  });
