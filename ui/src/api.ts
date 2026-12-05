// アプリ API の呼び出し口。型は contracts/app-api/openapi.yaml と一致させる(生成方法は UI 担当が提案)。
export const API_BASE = "/api/v1";

export interface Health {
  status: "ok";
  app_version: string;
  engine_version: string;
  schema_version: string;
  api_version: string;
}

export interface ApiError {
  error: { code: string; message: string; fields?: { field: string; message: string }[] };
}

export async function getHealth(): Promise<Health> {
  const res = await fetch(`${API_BASE}/health`);
  if (!res.ok) throw (await res.json()) as ApiError;
  return (await res.json()) as Health;
}
