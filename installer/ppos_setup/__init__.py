"""ProcessPlanningOS のセットアップとランチャー(配布物の中で、同梱の Python から動く)。

  python -m ppos_setup install    インストーラーが呼ぶ。DB の初期化、サービスの登録と起動、ユーザー作成、マイグレーション
  python -m ppos_setup uninstall  アンインストーラーが呼ぶ。サーバーとサービスを止めて登録を消す。記録(データ)は消さない
  pythonw -m ppos_setup serve     ローカルサーバーを起動する(ログオン時に自動で。動いていれば何もしない)
  pythonw -m ppos_setup open      サーバーが動いていなければ起動し、ブラウザで画面を開く(デスクトップのショートカット)
  python -m ppos_setup status     DB とサーバーの状態を表示する
"""
VERSION = "0.1.0"
