"""ProcessPlanningOS アプリケーション層。エンジン・DB・UI をつなぐ(持ち場: アプリ層担当)。"""

__version__ = "0.3.0"
API_VERSION = "0.4.0"          # contracts/app-api/openapi.yaml の info.version
ENGINE_CONTRACT_VERSION = "0.4.0"  # contracts/engine/schemas/common.schema.json
SCHEMA_VERSION = "0005"        # このアプリが前提にするスキーマ版(db/migrations の最新)
