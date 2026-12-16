export type Batch = {
  price: number;
  qty: number;
  age: string;
  profitPct: number;
};

export type Holding = {
  symbol: string;
  quantity: number;
  averagePrice: number;
  invested: number;
  weightPct: number;
  current: number;
  ltp: number;
  pnl: number;
  pnlPct: number;
  dayChangePct: number;
  positionChart?: PositionChartPoint[];
  positionReturns?: PositionReturn[];
  batches: Batch[];
};

export type PositionChartPoint = {
  label: string;
  value: number;
  distance: string | null;
  date?: string | null;
};

export type PositionReturn = {
  label: string;
  value: number;
};

export type SectorGroup = {
  sector: string;
  holdingsCount: number;
  invested: number;
  weightPct: number;
  current: number;
  pnl: number;
  pnlPct: number;
  holdings: Holding[];
};

export type MtfHolding = {
  symbol: string;
  mtfQty: number;
  mtfAvgPrice: number;
  mtfValue: number;
  initialMargin: number;
  ltp: number;
  pnl: number;
  dayChangePct: number;
  buyDate?: string;
  holdingDays?: number;
};

export type PortfolioSnapshot = {
  asOf: string;
  totals: {
    invested: number;
    current: number;
    pnl: number;
    pnlPct: number;
    dayPnl: number;
    dayPnlPct: number;
  };
  sectors: SectorGroup[];
  mtfHoldings: MtfHolding[];
};
