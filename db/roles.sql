-- DB ユーザーの作成(案。db/README.md「DB ユーザー」)。インストーラーが PostgreSQL の管理ユーザーで1回だけ流す。
-- パスワードはここに書かない(_common.md 13)。インストーラーが作成後に設定する(例: psql の \password)。
--   ppos_migrator: スキーマの所有者。マイグレーション(python -m ppos_app migrate)を当てる。
--   ppos_app:      アプリ層の実行時。テーブルの SELECT/INSERT/UPDATE/DELETE だけ(DDL 不可)。
-- 追記のみのテーブルの UPDATE/DELETE は、権限があってもトリガーが拒む。
-- 使い方: psql -v ON_ERROR_STOP=1 -v dbname=ppos -f db/roles.sql
\set ON_ERROR_STOP on
CREATE ROLE ppos_migrator LOGIN;
CREATE ROLE ppos_app LOGIN;
SELECT format('CREATE DATABASE %I OWNER ppos_migrator', :'dbname') \gexec
\connect :dbname
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO ppos_migrator;
GRANT USAGE ON SCHEMA public TO ppos_app;
-- これから ppos_migrator が作るテーブル・シーケンスに、ppos_app の権限を付ける
ALTER DEFAULT PRIVILEGES FOR ROLE ppos_migrator IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ppos_app;
ALTER DEFAULT PRIVILEGES FOR ROLE ppos_migrator IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO ppos_app;
