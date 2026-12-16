import { useLayoutEffect, useRef } from "react";
import type { PositionChartPoint, PositionReturn } from "../types";
import { formatPrice } from "../format";

type PositionLineChartProps = {
  points?: PositionChartPoint[];
  returns?: PositionReturn[];
};

export function PositionLineChart({ points = [], returns = [] }: PositionLineChartProps) {
  const chartRef = useRef<HTMLDivElement>(null);
  const focusedOnCurrentRef = useRef(false);

  useLayoutEffect(() => {
    const chart = chartRef.current;
    const current = chart?.querySelector<HTMLElement>("[data-position-current='true']");
    if (!chart || !current || focusedOnCurrentRef.current) return;

    focusedOnCurrentRef.current = true;
    chart.scrollLeft =
      current.getBoundingClientRect().left -
      chart.getBoundingClientRect().left +
      chart.scrollLeft -
      (chart.clientWidth - current.clientWidth) / 2;
  }, [points]);

  if (points.length === 0 && returns.length === 0) return null;

  const currentPoint = points.find(
    (point) => point.label === "LTP" || point.label === "Latest Close",
  );
  const monthlyPoints = points.filter((point) => /^[136]M (High|Low)$/.test(point.label));
  const nearestMonthlyLabels = new Set<string>();
  if (currentPoint) {
    const nearestAbove = monthlyPoints
      .filter((point) => point.value >= currentPoint.value)
      .reduce<PositionChartPoint | undefined>(
        (nearest, point) => (!nearest || point.value < nearest.value ? point : nearest),
        undefined,
      );
    const nearestBelow = monthlyPoints
      .filter((point) => point.value <= currentPoint.value)
      .reduce<PositionChartPoint | undefined>(
        (nearest, point) => (!nearest || point.value > nearest.value ? point : nearest),
        undefined,
      );
    if (nearestAbove) nearestMonthlyLabels.add(nearestAbove.label);
    if (nearestBelow) nearestMonthlyLabels.add(nearestBelow.label);
  }

  return (
    <div>
    {points.length > 0 && (
      <div
        ref={chartRef}
        className="position-line-chart-scroll w-full min-w-0 overflow-x-scroll px-1 pb-2 pt-1"
      >
      <div
        className="grid min-w-max"
        style={{ gridTemplateColumns: `repeat(${points.length}, minmax(4.25rem, 1fr))` }}
      >
        {points.map((point, index) => {
          const current = point.label === "LTP" || point.label === "Latest Close";
          const dateLabel = point.date
            ? new Intl.DateTimeFormat(undefined, { month: "short", year: "numeric" }).format(
                new Date(`${point.date}T00:00:00`),
              )
            : null;
          const distanceValue = point.distance ? Number(point.distance.replace("%", "")) : 0;
          const distanceColor =
            distanceValue > 0 ? "#7DCE9B" : distanceValue < 0 ? "#BE123C" : "#64748B";
          const markerColor = current
            ? "#FFB15C"
            : nearestMonthlyLabels.has(point.label)
              ? "#38BDF8"
              : distanceColor;

          return (
            <div
              key={`${point.label}-${point.value}`}
              data-position-current={current ? "true" : undefined}
              className={`grid grid-rows-[0.9rem_0.75rem_0.5rem_auto] items-center rounded text-center ${
                current ? "bg-amber-100/10" : ""
              }`}
              title={`${point.label}${point.date ? ` ${point.date}` : ""} ${formatPrice(point.value)}${point.distance ? ` ${point.distance}` : ""}`}
            >
              <span className="whitespace-nowrap text-[10px] leading-none text-terminal-ink">
                {point.label}
              </span>
              <span className="whitespace-nowrap text-[9px] leading-none text-terminal-muted">
                {dateLabel ?? "\u00a0"}
              </span>
              <span className="flex w-full items-center">
                <span className={`h-0.5 flex-1 ${index === 0 ? "bg-transparent" : "bg-terminal-muted/60"}`} />
                <span className="h-1.5 w-1.5 flex-none rounded-full border" style={{ backgroundColor: markerColor }} />
                <span className={`h-0.5 flex-1 ${index === points.length - 1 ? "bg-transparent" : "bg-terminal-muted/60"}`} />
              </span>
              <span className="grid text-[10px] leading-none">
                <span className="font-bold" style={{ color: markerColor }}>{formatPrice(point.value)}</span>
                <span className="mt-0.5 font-bold" style={{ color: distanceColor }}>{point.distance ?? "\u00a0"}</span>
              </span>
            </div>
          );
        })}
      </div>
      </div>
    )}
    {returns.length > 0 && (
      <div className="flex flex-wrap gap-x-3 gap-y-1 px-1 pb-1 text-[10px] leading-tight text-terminal-muted">
        {returns.map((positionReturn) => {
          const tone =
            positionReturn.value > 0
              ? "text-terminal-entry"
              : positionReturn.value < 0
                ? "text-terminal-avoid"
                : "text-terminal-muted";
          return (
            <span key={positionReturn.label} className="whitespace-nowrap">
              {positionReturn.label}{" "}
              <span className={`font-bold ${tone}`}>
                {`${positionReturn.value >= 0 ? "+" : ""}${positionReturn.value.toFixed(1)}%`}
              </span>
            </span>
          );
        })}
      </div>
    )}
    </div>
  );
}
