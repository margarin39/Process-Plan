// モックデータ(fixture.ts)の形。アプリ API の形ではない(モックが API の形に変換する)。

export interface MockOrder {
  id: number;
  code: string;
  part_id: number;
  part_code: string;
  part_name: string;
  /** 1個あたりの重量(g) */
  weight_g: number;
  quantity: number;
  due_date: string;
  /** 元の計画を作った後に入った急な注文(元の計画には入っていない) */
  added_after_plan?: boolean;
}

export interface MockLot {
  lot_no: string;
  date: string;
  pour_index: number;
  /** [order_id, quantity] */
  items: [number, number][] | number[][];
}

export interface MockFixture {
  source: string;
  /** モックの「今日」 */
  today: string;
  settings: {
    pour_capacity_kg: number;
    min_fill_kg: number;
    unit_price_yen_per_kg: number | null;
    remelt_loss_rate: number | null;
    default_pours_per_day: number;
  };
  period_from: string;
  period_to: string;
  orders: MockOrder[];
  days: {
    date: string;
    holiday_name: string | null;
    override: { is_working: boolean; pour_count: number | null; reason: string | null } | null;
  }[];
  lots: MockLot[];
  unassigned: { order_id: number; quantity: number; reason: string }[];
}
